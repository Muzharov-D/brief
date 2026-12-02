# -*- coding: utf-8 -*-
"""Окно Огонька: задачи, обещания, встречи и люди для экрана core/wizard/app.html.

Читает и меняет всё командами `brief run` (задачи, календарь, обещания, подтверждения), поэтому действия из окна
проходят политику компании и попадают в журнал так же, как действия агентов, только от имени самого владельца.
Справочник людей и реестр обязательств читает напрямую из рабочей папки: это файлы владельца на этом компьютере.
"""
import html
import json
import re
import subprocess
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import brief
import commitments as C
import people as P

AGENT_LISTS = {"Из созвонов", "Из переписки", "Жду от других", "Подготовка к встречам", "Срочно", "Оплаты", "Дни рождения"}
WAITING = "Жду от других"
INBOX_DAYS = 3
SEEN = "ui.json"   # в ~/.brief/state: какие найденные Огоньком задачи владелец уже разобрал, последний список
NOTE_KEYS = {"созвон": "call", "протокол": "protocol", "где": "where", "когда": "when", "кому": "to", "источник": "source",
             "от кого": "from", "кто": "from"}
STOP = set("и в во на с со к ко по о об от до за из у для не что как это то же ли бы мы вы он она они их его ее её"
           " мне нам вам при про через после над под".split())


def ws():
    return brief.base_workspace()


def state_file():
    return brief.STATE / SEEN


def load_state():
    try:
        return json.loads(state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(st):
    f = state_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = P.tmp_path(f)
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)


def parse_notes(notes):
    """Заметки задач, которые пишут агенты: «Созвон: тема, дата», «Протокол: путь», «Где: Telegram, Имя»,
    «Когда: …», «Кому: …». Остальные строки остаются текстом."""
    out, rest = {}, []
    for line in (notes or "").splitlines():
        m = re.match(r"^\s*([А-Яа-яЁё ]{2,12}):\s*(.+)$", line)
        k = NOTE_KEYS.get(m.group(1).strip().lower()) if m else None
        if k and k not in out:
            out[k] = m.group(2).strip()
        elif line.strip():
            rest.append(line.strip())
    kind = "note"
    where = (out.get("where") or out.get("source") or "").lower()
    if out.get("call") or out.get("protocol"):
        kind = "call"
    elif "telegram" in where or "чат" in where:
        kind = "tg"
    elif "письм" in where or "почт" in where or "@" in where:
        kind = "mail"
    elif "бот" in where or "голос" in where:
        kind = "bot"
    label = out.get("call") or out.get("where") or out.get("source") or ""
    return {"kind": kind, "label": label, "when": out.get("when", ""), "to": out.get("to", ""),
            "protocol": out.get("protocol", ""), "text": "\n".join(rest)}


def person_of(task, origin, names):
    """С кем связана задача: «Имя Фамилия: что» в заголовке (так агенты пишут ожидания), «Кому:», «Где: чат, Имя»."""
    m = re.match(r"^([А-ЯЁA-Z][а-яёa-z]+(?:\s+[А-ЯЁA-Z][а-яёa-z]+){0,2})\s*:\s+", task.get("title", ""))
    cands = [m.group(1)] if m else []
    cands += [origin.get("to", "")]
    where = origin.get("label", "")
    if "," in where:
        cands.append(where.split(",", 1)[1].strip())
    for i, c in enumerate(cands):
        c = re.sub(r"\s*\(.*?\)", "", c or "").strip()
        if not c:
            continue
        low = c.lower()
        for n in names:
            if low == n.lower() or low in n.lower().split() or n.lower().startswith(low):
                return n
        known = by_surname(c, names)  # «Написать Орлову: …» это Павел Орлов, а не человек «Написать Орлову»
        if known:
            return known
        # незнакомое имя берём, только если оно похоже на человека: из заголовка кириллицей
        # («Render: упал сервер» не человек), из «Кому:» и «Где:» и латиницей; глагол («Написать») не имя
        human = r"^[А-ЯЁ][а-яё]+(?:\s+[А-ЯЁ][а-яё]+){0,2}$" if (m and i == 0) else r"^[А-ЯЁA-Z][а-яёa-z]+(?:\s+[А-ЯЁA-Z][а-яёa-z]+){0,2}$"
        if re.match(human, c) and not any(w.lower().endswith(("ть", "ти", "чь")) for w in c.split()):
            return c
    # «Обсудить с Орловым»: фамилия из справочника в любом падеже внутри заголовка
    return by_surname(task.get("title", ""), names)


def by_surname(text, names):
    """Фамилия из справочника в любом падеже: «Орловым», «Орлову» и «Орлов» дают Павла Орлова."""
    words = re.findall(r"[А-ЯЁ][а-яё]{3,}", text or "")
    for n in names:
        sur = n.split()[-1]
        if len(n.split()) < 2 or len(sur) < 5:
            continue
        stem = sur[:len(sur) - 2] if sur.endswith(("ий", "ой", "ая", "ый")) else sur[:len(sur) - 1] if sur.endswith(("а", "я")) else sur
        if any(w.startswith(stem) and len(w) - len(stem) <= 3 for w in words):
            return n
    return ""


def run_parallel(jobs):
    out = {}

    def one(k, f):
        try:
            out[k] = f()
        except Exception as e:  # noqa: BLE001
            out[k] = {"error": f"{type(e).__name__}: {e}"}
    ts = [threading.Thread(target=one, args=(k, f)) for k, f in jobs.items()]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return out


def board(sh):
    """Всё для окна одним ответом: задачи, выполненные, встречи на три дня, обещания, люди, подтверждения."""
    t0 = time.time()
    p = brief.load_profile()
    caps = {c for c, _ in brief.bound_pairs(p)}
    jobs = {"approvals": lambda: sh(["run", "approvals", "list"], 30)}
    if "tasks" in caps:
        jobs["tasks"] = lambda: sh(["run", "tasks", "list", "21", "all"], 90)
        jobs["done"] = lambda: sh(["run", "tasks", "done", "60"], 90)  # 60 дней: надёжность команды по закрытым
    if "calendar" in caps:
        jobs["calendar"] = lambda: sh(["run", "calendar", "72", "0"], 90)
        jobs["calendar_wide"] = lambda: sh(["run", "calendar", str(MW_AHEAD * 24), str(MW_BACK * 24)], 90)
    r = run_parallel(jobs)
    w = ws()
    book = P.Book(w, p.get("name", ""))
    reg = C.Registry(w, book)
    names = [x["name"] for x in book.people if x.get("id") != "me" and len((x.get("name") or "").split()) >= 1]
    st = load_state()
    seen = st.get("seen", {})

    tl = r.get("tasks") if isinstance(r.get("tasks"), dict) else {}
    today = tl.get("today") or date.today().isoformat()
    by_key = {x.get("key"): x for x in reg.items if x.get("key")}
    by_task = {str((x.get("task") or {}).get("id")): x for x in reg.items if (x.get("task") or {}).get("id")}
    tasks = []
    for src, undated in (("due", False), ("agent_lists_undated", True), ("undated_other", True)):
        for t in tl.get(src, []) or []:
            tasks.append(task_view(t, today, names, by_key, by_task, seen))
    done = []
    dl = r.get("done") if isinstance(r.get("done"), dict) else {}
    for t in dl.get("completed", []) or []:
        v = task_view(t, today, names, by_key, by_task, seen)
        v["done"] = t.get("completed", "")
        done.append(v)

    meets = [meeting_view(e, names) for e in ((r.get("calendar") if isinstance(r.get("calendar"), dict) else {}).get("events") or [])
             if not e.get("canceled")]

    prom = [commit_view(x) for x in reg.items if x.get("status") in ("open", "check")]
    appr = r.get("approvals") if isinstance(r.get("approvals"), dict) else {}
    lists = tl.get("lists") or sorted((tl.get("open_by_list") or {}).keys())
    errors = {k: v["error"] for k, v in r.items() if isinstance(v, dict) and v.get("error") and k != "calendar_wide"}
    b = {"today": today, "now": datetime.now().isoformat(timespec="minutes"), "owner": p.get("name", ""),
            "tasks": tasks, "done": done, "meetings": meets, "promises": prom,
            "approvals": appr.get("ждут", []), "lists": [x for x in lists if x != "Брифинг"],
            "agent_lists": sorted(AGENT_LISTS), "default_list": st.get("list") or "",
            "people": [{"id": x["id"], "name": x["name"], "role": x.get("role", ""), "email": bool(x.get("emails")),
                        "agenda": x.get("agenda") or []} for x in book.people if x.get("id") != "me"],
            "agents": brief.agent_status(), "can_update": "tasks" in caps and bound(p, "tasks") == "apple-reminders",
            "errors": errors}
    import focus as F
    b["focus"] = F.rank(b)[:12]  # окно показывает первые три не отложенных, остальные на замену
    b["focus_skip"] = (st.get("focus_skip") or {}).get(today, [])
    b["clashes"] = F.clashes(b)
    b["team"] = F.team(b, reg.reliability(date.fromisoformat(today)))
    import decisions as D
    b["unowned"] = D.unowned(D.protocols(w, p.get("name", "")), tasks + [{**x, "done": True} for x in done],
                             st.get("decided") or {}, date.fromisoformat(today))
    b["touch"] = touch(sh, prom)
    import meetings as M
    wide = r.get("calendar_wide") if isinstance(r.get("calendar_wide"), dict) else {}
    b["meet_check"] = M.check(wide.get("events") or [], D.protocols(w, p.get("name", "")), st.get("meet_hide") or {})
    ru = by_book(names)
    for m in b["meet_check"]:  # в карточке и в приветствии черновика имя по-русски
        m["organizer"] = ru(m["organizer"])
    b["ms"] = int((time.time() - t0) * 1000)
    _last.update(at=time.time(), board=b)
    return b


def plain(a):
    """«Muzharov Dmitriy (принял)»: календарь дописывает ответ участника в скобках."""
    return re.sub(r"\s*\(.*?\)", "", a or "").strip()


def by_book(names):
    """Имя из Exchange по справочнику: «Orlov Pavel» = «Павел Орлов»; кого нет в справочнике, как пришёл."""
    sk = {frozenset(P.skeleton(w) for w in n.split()): n for n in names if len(n.split()) >= 2}
    return lambda a: sk.get(frozenset(P.skeleton(w) for w in plain(a).split()), plain(a))


def meeting_view(e, names):
    """Встреча для окна и документов: участники по справочнику, без владельца."""
    ru = by_book(names)
    att, mails = [plain(a) for a in e.get("attendees") or []], e.get("attendee_emails") or []
    org, me = plain(e.get("organizer", "")), plain(e.get("me"))
    org_mail = mails[att.index(org)] if org in att and att.index(org) < len(mails) else (org if "@" in org else "")
    emails = [mails[i] for i, a in enumerate(att) if a != me and i < len(mails) and "@" in str(mails[i])]
    return {"title": e.get("title", ""), "start": e.get("start", ""), "end": e.get("end", ""),
            "all_day": e.get("all_day", False), "organizer_email": org_mail, "emails": emails,
            "i_organize": bool(org) and org == me, "people": [ru(a) for a in att if a != me],
            "organizer": ru(e.get("organizer", "")),
            "links": [html.unescape(x) for x in e.get("links") or []],  # из заметок встречи приходит «&amp;»
            "location": e.get("location", ""), "my_status": e.get("my_status", "")}


_last = {"at": 0, "board": None}   # последняя доска: карточке встречи не нужно ждать её заново


def last_board(sh, fresh=180):
    if _last["board"] and time.time() - _last["at"] < fresh:
        return _last["board"]
    return board(sh)


def focus_skip(task_id, back=False):
    """«Не сегодня»: дело уходит из трёх главных до конца дня, его место занимает следующее."""
    st = load_state()
    today = date.today().isoformat()
    ids = [x for x in (st.get("focus_skip") or {}).get(today, []) if x != task_id]
    if not back:
        ids.append(task_id)
    st["focus_skip"] = {today: ids}
    save_state(st)
    return {"ok": True, "skip": ids}


def meeting_card(sh, k):
    """Карточка встречи для окна: та же, что приходит в бота за пять минут до начала."""
    import focus as F
    b = last_board(sh)
    m = next((x for x in b.get("meetings") or [] if F.key(x) == k), None)
    if not m:
        b = board(sh)
        m = next((x for x in b.get("meetings") or [] if F.key(x) == k), None)
    if not m:
        return {"error": "встреча не нашлась в календаре"}
    b = {**b, "now": datetime.now().isoformat(timespec="minutes")}
    return F.gather(sh, b, m, book())


def bound(p, cap):
    return dict(brief.bound_pairs(p)).get(cap, "")


def task_view(t, today, names, by_key, by_task, seen):
    o = parse_notes(t.get("notes"))
    c = by_task.get(str(t.get("id"))) or by_key.get(t.get("key"))
    v = {"id": t.get("id") or "", "title": t.get("title", ""), "list": t.get("list", ""), "due": t.get("due", ""),
         "time": t.get("time", ""), "late": t.get("overdue_days", 0), "notes": t.get("notes", ""),
         "key": t.get("key", ""), "created": t.get("created", ""), "priority": t.get("priority", ""),
         "agent": bool(t.get("key")) or t.get("list") in AGENT_LISTS, "origin": o,
         "waiting": t.get("list") == WAITING}
    v["who"] = ""
    if c:
        v["promise"] = commit_view(c)
        v["waiting"] = c.get("owner") != "me"
        v["who"] = c.get("owner_name") if v["waiting"] else c.get("to_name") or ""
    if not v["who"]:
        v["who"] = person_of(t, o, names)
    fresh = v["agent"] and v["created"] and v["created"][:10] >= (date.fromisoformat(today) - timedelta(days=INBOX_DAYS)).isoformat()
    v["inbox"] = bool(fresh) and v["id"] not in seen
    return v


def commit_view(x):
    return {"id": x.get("id"), "what": x.get("what", ""), "mine": x.get("owner") == "me",
            "who": x.get("to_name") if x.get("owner") == "me" else x.get("owner_name"),
            "due": x.get("due") or "", "status": x.get("status"), "source": x.get("source") or {},
            "history": x.get("history") or [], "task": x.get("task") or {}}


def tmp_json(obj):
    d = ws() / ".tmp"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"ui-{int(time.time() * 1000)}.json"
    f.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return f


def update(sh, items):
    """Правка задач владельцем: срок, время, заголовок, заметки, список, готово или вернуть."""
    clean = []
    for it in items[:50]:
        x = {k: it[k] for k in ("id", "due", "time", "title", "notes", "list", "done", "priority") if k in it}
        if x.get("id"):
            clean.append(x)
    if not clean:
        return {"error": "нечего менять"}
    f = tmp_json({"items": clean})
    try:
        out = sh(["run", "tasks", "update", str(f)], 90)
    finally:
        f.unlink(missing_ok=True)
    if any("done" in x for x in clean):  # обещания сверяются с задачами: закрытая задача закрывает обещание
        threading.Thread(target=lambda: sh(["run", "commitments", "check"], 120), daemon=True).start()
    return out


def add(sh, item):
    title = (item.get("title") or "").strip()
    if not title:
        return {"error": "пустая задача"}
    x = {"title": title[:300], "list": item.get("list") or "Из переписки"}
    for k in ("due", "time", "notes"):
        if item.get(k):
            x[k] = item[k]
    if item.get("priority") == "high":
        x["priority"] = "high"
    f = tmp_json({"items": [x]})
    try:
        out = sh(["run", "tasks", "add", str(f)], 90)
    finally:
        f.unlink(missing_ok=True)
    st = load_state()
    st["list"] = x["list"]
    save_state(st)
    return out


def mark_seen(ids):
    st = load_state()
    seen = st.setdefault("seen", {})
    now = datetime.now().isoformat(timespec="minutes")
    for i in ids:
        seen[str(i)] = now
    old = (datetime.now() - timedelta(days=30)).isoformat()
    st["seen"] = {k: v for k, v in seen.items() if v >= old}
    save_state(st)
    return {"ok": True}


def words(s):
    return {P.skeleton(w)[:6] for w in re.findall(r"[а-яёa-z]{3,}", (s or "").lower()) if w not in STOP}


def origin(task):
    """Откуда задача: строки протокола созвона, ближе всего к её заголовку. Путь только внутри рабочей папки."""
    o = parse_notes(task.get("notes"))
    ref = o.get("protocol") or ((task.get("promise") or {}).get("source") or {}).get("ref") or ""
    out = {"kind": o["kind"], "label": o["label"], "when": o["when"], "text": o["text"]}
    if not ref:
        return out
    base = ws().resolve()
    f = (base / ref).resolve() if not Path(ref).is_absolute() else Path(ref).resolve()
    if base not in f.parents:
        # задачи, записанные до переезда рабочей папки, хранят старый путь: ищем тот же файл в нынешней
        f = (base / f.parent.name / f.name).resolve()
    if base not in f.parents or not f.is_file():
        return out
    lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
    title = lines[0].lstrip("# ").strip() if lines else f.stem
    want = words(task.get("title"))
    best, score = -1, 0
    for i, ln in enumerate(lines):
        if not ln.strip() or ln.startswith("#"):
            continue
        sc = len(want & words(ln))
        if sc > score:
            best, score = i, sc
    out.update({"protocol": str(f.relative_to(base)), "protocol_title": title})
    if best >= 0 and score >= 1:
        lo, hi = max(1, best - 1), min(len(lines), best + 2)
        out["lines"] = [{"text": re.sub(r"^[-*]\s*(\[[ x]\]\s*)?", "", lines[i]).strip(), "key": i == best}
                        for i in range(lo, hi) if lines[i].strip() and not lines[i].startswith("#")]
    return out


def open_file(rel):
    base = ws().resolve()
    f = (base / rel).resolve()
    if base not in f.parents or not f.exists():
        return {"error": "нет такого файла в рабочей папке"}
    if brief.PLATFORM == "mac":
        subprocess.Popen(["open", str(f)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"ok": True}


def api(name, body, sh):
    if name == "board":
        return board(sh)
    if name == "update":
        return update(sh, body.get("items") or [])
    if name == "add":
        return add(sh, body)
    if name == "seen":
        return mark_seen(body.get("ids") or [])
    if name == "origin":
        return origin(body.get("task") or {})
    if name == "open":
        return open_file(body.get("path", ""))
    if name == "promise":  # обещание закрыть или снять
        act = "close" if body.get("action") == "close" else "drop"
        return sh(["run", "commitments", act, str(body.get("id", "")), body.get("text", "")], 60)
    if name == "agenda":  # к разговору: через brief run people agenda, как у бота
        pid, act = str(body.get("person", "")), body.get("action")
        if act == "add":
            return sh(["run", "people", "agenda", "add", pid, str(body.get("text", ""))[:500]], 60)
        if act == "done":
            return sh(["run", "people", "agenda", "done", pid, str(body.get("n", ""))], 60)
        return {"error": "agenda: add или done"}
    if name == "focus_skip":
        return focus_skip(str(body.get("id", "")), bool(body.get("back")))
    if name == "meeting_card":
        return meeting_card(sh, str(body.get("key", "")))
    if name == "decisions":  # журнал решений: поиск по вопросу или всё подряд
        import decisions as D
        items = D.journal(D.protocols(ws(), owner_name()))
        q = str(body.get("q") or "").strip()[:200]
        return {"query": q, "decisions": D.search(items, q, 20) if q else items[:200]}
    if name == "decided":  # договорённость без хозяина разобрана: взял себе, поручил или не нужно
        remember("decided", str(body.get("key", "")), bool(body.get("back")))
        return {"ok": True}
    if name == "meet_hide":  # «Оставить» по встрече или «не спрашивать» про всю серию
        remember("meet_hide", str(body.get("key", ""))[:300], bool(body.get("back")))
        return {"ok": True}
    if name == "meet_draft":
        return meet_draft(sh, str(body.get("key", "")), str(body.get("kind", "")), str(body.get("deputy") or "")[:100])
    if name == "handover":
        return handover(sh, str(body.get("end") or ""), str(body.get("person") or ""), bool(body.get("draft")))
    if name == "report":
        r = weekly_report(sh, int(body.get("days") or 7))
        if not r.get("error"):
            open_file(r["path"])
        return r
    if name == "touch":
        return {"people": touch(sh, None, bool(body.get("refresh"))), "running": _touch["running"]}
    if name == "inbound":
        return inbound(sh, bool(body.get("refresh")))
    if name == "ask_take":
        return ask_take(sh, body.get("item") or {})
    if name in ("ask_hide", "same_hide"):
        remember(name, str(body.get("key", ""))[:100], bool(body.get("back")))
        return {"ok": True}
    if name == "same_answer":
        return same_answer(sh, str(body.get("key", "")))
    if name == "same_delegate":
        return same_delegate(sh, str(body.get("key", "")), str(body.get("person", "")))
    if name in ("silent", "silent_hide", "nudge", "delegate", "move_meeting", "open_url"):
        return leader_api(name, body, sh)
    if name == "approval":
        act = "confirm" if body.get("action") == "confirm" else "reject"
        return sh(["run", "approvals", act, str(int(body.get("n", 0)))], 600)
    return {"error": f"нет такого действия: {name}"}


# ---------- инструменты руководителя (core/leader.py) ----------

SILENT = "ui-silent.json"
_scan = {"running": False}


def owner_name():
    return brief.load_profile().get("name", "")


def book():
    return P.Book(ws(), owner_name())


def silent(sh, refresh=False):
    """Кто молчит: последний найденный список сразу, новый поиск в фоне, если список старше получаса."""
    import leader as L
    f = brief.STATE / SILENT
    try:
        cache = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    stale = not cache.get("at") or datetime.now() - datetime.fromisoformat(cache["at"]) > timedelta(minutes=L.FRESH_MIN)
    if (refresh or stale) and not _scan["running"]:
        _scan["running"] = True

        def go():
            try:
                res = L.scan(sh, book())
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
            finally:
                _scan["running"] = False
        threading.Thread(target=go, daemon=True).start()
    st = load_state()
    hide, nudged = st.get("silent_hide", {}), st.get("nudged", {})
    items = []
    for x in cache.get("items", []):
        if x["key"] in hide:
            continue
        if x["key"] in nudged:
            x = {**x, "nudged": nudged[x["key"]]}
        items.append(x)
    return {"items": items, "at": cache.get("at", ""), "errors": cache.get("errors", {}), "running": _scan["running"]}


# ---------- входящие: просьбы к сроку и один и тот же вопрос (core/inbound.py) ----------

INBOUND = "ui-inbound.json"
INBOUND_FRESH = timedelta(hours=1)
_inb = {"running": False}


def inbound_scan(sh):
    """Почта и прочитанные личные чаты за неделю. Почта отдаёт текст письма по одному (секунды на письмо), поэтому
    два прохода: сначала все письма без текста, потом текст только писем живых людей, адресованных вам."""
    import inbound as I
    h = str(I.DAYS * 24)
    r = run_parallel({"head": lambda: sh(["run", "mail", h, "0"], 600),
                      "sent": lambda: sh(["run", "mail", h, "0", "sent"], 600),
                      # сессия Telegram одна (sqlite): два запроса сразу дают «database is locked», поэтому по очереди
                      "tg": lambda: {"in": sh(["run", "tg", "inbox", h], 600), "sent": sh(["run", "tg", "sent", h], 600)}})
    tg = r.get("tg") if isinstance(r.get("tg"), dict) else {}
    r.update({"tg_in": tg.get("in"), "tg_sent": tg.get("sent")})
    r.pop("tg", None)
    lst = lambda v: v if isinstance(v, list) else []  # noqa: E731
    errors = {k: v["error"] for k, v in r.items() if isinstance(v, dict) and v.get("error")}
    x = I.Inbound(book())
    sent = lst(r.get("sent"))
    want = I.body_filter(m for m, _ in x.mail_in(lst(r.get("head")), sent))
    inbox = []
    if want:
        full = sh(["run", "mail", h, "1500", "inbox", want], 900)
        if isinstance(full, dict) and full.get("error"):
            errors["inbox"] = full["error"]
        inbox = lst(full)
    tg_in = (r.get("tg_in") if isinstance(r.get("tg_in"), dict) else {}).get("awaiting_reply") or []
    tg_sent = (r.get("tg_sent") if isinstance(r.get("tg_sent"), dict) else {}).get("chats_with_my_messages") or []
    personal = [c for c in tg_in + tg_sent if c.get("type") == "личный"]
    return {"at": datetime.now().isoformat(timespec="minutes"), "asks": x.asks(inbox, sent, tg_in),
            "questions": x.questions(inbox, sent, personal), "errors": errors}


def inbound(sh, refresh=False, wait=False):
    """Последнее найденное сразу, новый поиск в фоне раз в час. wait: дождаться свежего (команда и агент)."""
    import inbound as I
    f = brief.STATE / INBOUND
    try:
        cache = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    stale = not cache.get("at") or datetime.now() - datetime.fromisoformat(cache["at"]) > INBOUND_FRESH

    def go():
        try:
            res = inbound_scan(sh)
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = P.tmp_path(f)
            tmp.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(f)
            return res
        finally:
            _inb["running"] = False
    if (refresh or stale) and wait:
        _inb["running"] = True
        cache = go()
    elif (refresh or stale) and not _inb["running"]:
        _inb["running"] = True
        threading.Thread(target=go, daemon=True).start()
    st = load_state()
    hide = {**st.get("ask_hide", {}), **st.get("same_hide", {})}
    tasks = [t for t in (_last["board"] or {}).get("tasks") or []] + list((_last["board"] or {}).get("done") or [])
    asks = [a for a in cache.get("asks") or [] if a["key"] not in hide and not ask_covered(a, tasks)]
    for a in asks:
        a["left"] = (date.fromisoformat(a["due"]) - date.today()).days
    return {"asks": asks, "same": I.same(cache.get("questions") or [], hide), "at": cache.get("at", ""),
            "errors": cache.get("errors", {}), "running": _inb["running"]}


def ask_covered(a, tasks):
    """По просьбе уже есть задача: похожий заголовок (общие основы слов) у задачи этого человека или без человека."""
    import decisions as D
    import leader as L
    w = D.stems(a["title"]) - D.stems(a.get("said") or "")
    if len(w) < 2:
        return False
    sur = L.surname(a.get("who") or "")
    for t in tasks:
        b = D.stems(t.get("title"))
        if len(w & b) >= max(2, (len(w) + 1) // 2) and (not t.get("who") or not sur or sur[:4].lower() in t["who"].lower()):
            return True
    return False


def ask_take(sh, a):
    """Просьба в «Я должен»: задача со сроком в «Из переписки» и обещание в реестре, откуда оно."""
    if not a.get("title") or not a.get("due"):
        return {"error": "нет просьбы или срока"}
    where = f"письмо «{a.get('subject', '')}»" if a.get("via") == "mail" else "Telegram"
    notes = f"Кому: {a.get('who', '')}\nГде: {where}\nКогда: {a.get('at', '').replace('T', ' ')}\n«{a.get('ask', '')}»"
    r = add(sh, {"title": a["title"], "due": a["due"], "time": a.get("time") or "", "notes": notes, "list": "Из переписки"})
    if isinstance(r, dict) and r.get("error"):
        return r
    f = tmp_json({"items": [{"key": a["key"], "what": a["title"], "owner": "me", "to": a.get("person") or a.get("who", ""),
                             "due": a["due"], "task": {"list": "Из переписки", "title": a["title"]},
                             "source": {"kind": a.get("via", "mail"), "title": a.get("subject") or a.get("who", ""),
                                        "date": a.get("at", "")[:10]}}]})
    try:
        c = sh(["run", "commitments", "add", str(f)], 60)
    finally:
        f.unlink(missing_ok=True)
    remember("ask_hide", a["key"])
    return {"ok": True, "promise": isinstance(c, dict) and not c.get("error")}


def same_find(sh, key):
    return next((g for g in inbound(sh)["same"] if g["key"] == key), None)


def same_answer(sh, key):
    """Один ответ всем, кто спросил: черновик в Почте на адреса из писем; кто спрашивал в Telegram, тем текст."""
    import inbound as I
    g = same_find(sh, key)
    if not g:
        return {"error": "вопрос не нашёлся, обновите окно"}
    text, to = I.answer_all_text(g, owner_name()), I.emails_of(g)
    tg = sorted({q["who"] for q in g["asked"] if q["via"] == "tg"})
    if not to:
        return {"text": text, "tg": tg}
    subj = next((q["subject"] for q in g["asked"] if q.get("subject")), "") or "Ответ на ваш вопрос"
    ok, why = saved(draft(sh, to, subj if re.match(r"^\s*(re|ответ)\s*:", subj, re.I) else "Re: " + subj, text,
                          next((q.get("account", "") for q in g["asked"] if q.get("account")), "")))
    if ok:
        remember("same_hide", key)
    return {"draft": ok, "text": text, "tg": tg, **({} if ok else {"error": why})}


def same_delegate(sh, key, pid):
    """Поручить вопрос: черновик человеку со списком, кто и что спросил, и задача в «Жду от других»."""
    import inbound as I
    import leader as L
    g, p = same_find(sh, key), book().get(pid) if pid else None
    if not g or not p:
        return {"error": "вопрос или человек не нашлись"}
    text = I.delegate_text(g, p["name"], owner_name())
    out = {"text": text}
    if p.get("emails"):
        ok, why = saved(draft(sh, p["emails"][:1], "Вопрос: " + g["about"][:80], text))
        out["draft"] = ok
        if not ok:
            out["draft_error"] = why
    r = add(sh, {"title": f"{L.surname(p['name'])}: ответить людям на вопрос «{g['about'][:80]}»", "list": WAITING,
                 "due": (date.today() + timedelta(days=2)).isoformat()})
    out["task"] = not (isinstance(r, dict) and r.get("error"))
    remember("same_hide", key)
    return out


MW_AHEAD, MW_BACK = 8, 60   # встречи без смысла: неделя вперёд, история серий за два месяца


def meet_draft(sh, key, kind, deputy=""):
    """Черновик организатору встречи без смысла: попросить повестку, прислать заместителя или отказаться."""
    import meetings as M
    if kind not in ("agenda", "deputy", "decline"):
        return {"error": "черновик: agenda, deputy или decline"}
    m = next((x for x in (last_board(sh).get("meet_check") or []) if x["key"] == key), None)
    if not m:
        return {"error": "встреча не нашлась, обновите окно"}
    text = M.draft_text(kind, m, owner_name(), deputy)
    if not m.get("organizer_email"):
        return {"error": "у встречи нет адреса организатора", "text": text}
    ok, why = saved(draft(sh, [m["organizer_email"]], M.subject(kind, m), text))
    return {"draft": True, "text": text} if ok else {"error": why, "text": text}


def write_doc(folder, name, text):
    """Документ в рабочую папку: «Передача/…», «Отчёты/…». Имя без запрещённых в файлах знаков."""
    d = ws() / folder
    d.mkdir(parents=True, exist_ok=True)
    f = d / (re.sub(r'[\\/:*?"<>|]+', " ", name).strip() + ".md")
    tmp = P.tmp_path(f)
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(f)
    return f"{folder}/{f.name}"


def handover(sh, end, person="", make_draft=False):
    """Пакет передачи дел до даты end: файл в «Передача», по желанию черновик письма заместителю."""
    import report as R
    try:
        stop = date.fromisoformat(end[:10])
    except ValueError:
        return {"error": "нужна дата, до которой передаются дела"}
    today = date.today()
    if stop < today:
        return {"error": "дата уже прошла"}
    p = book().get(person) if person else None
    to = p["name"] if p else person
    cal = sh(["run", "calendar", str(((stop - today).days + 1) * 24), "0"], 90)
    b = board(sh)
    names = [x["name"] for x in b.get("people") or []]
    events = [meeting_view(e, names) for e in cal.get("events") or [] if not e.get("canceled")] \
        if isinstance(cal, dict) and not cal.get("error") else None
    text = R.handover(b, owner_name(), to, today.isoformat(), stop.isoformat(), b.get("unowned") or [], b.get("touch") or [], events)
    path = write_doc("Передача", f"{today.isoformat()} {to or 'заместителю'}", text)
    out = {"path": path, "text": text}
    if make_draft and p and p.get("emails"):
        ok, why = saved(draft(sh, p["emails"][:1], f"Передача дел: {R.period(today.isoformat(), stop.isoformat())}", text))
        out["draft"] = ok
        if not ok:
            out["draft_error"] = why
    return out


def weekly_report(sh, days=7):
    """Отчёт наверх за последние дни: черновик в «Отчёты», правит и отправляет владелец."""
    import decisions as D
    import report as R
    b = board(sh)
    start, end = R.week_bounds(date.fromisoformat(b["today"]), max(1, min(days, 31)))
    text = R.weekly(b, D.protocols(ws(), owner_name()), start, end, b.get("unowned") or [], b.get("team") or [])
    return {"path": write_doc("Отчёты", f"{end} отчёт за {R.period(start, end)}", text), "text": text}


TOUCH = "ui-touch.json"
TOUCH_FRESH = 3 * 3600   # календарь и Telegram по важным людям пересчитываются не чаще раза в три часа
_touch = {"running": False}


def touch(sh, promises=None, refresh=False):
    """Важные люди без контакта: последний подсчёт сразу, новый в фоне (Telegram ищется по человеку, это долго)."""
    import decisions as D
    import touch as T
    f = brief.STATE / TOUCH
    try:
        cache = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    try:
        age = time.time() - datetime.fromisoformat(cache["at"]).timestamp()
    except (KeyError, ValueError):
        age = TOUCH_FRESH + 1
    if (refresh or age > TOUCH_FRESH) and not _touch["running"]:
        _touch["running"] = True
        prom = promises if promises is not None else [commit_view(x) for x in C.Registry(ws(), book()).items
                                                      if x.get("status") in ("open", "check")]

        def go():
            try:
                res = T.scan(sh, ws(), book(), D.protocols(ws(), owner_name()), prom)
                f.parent.mkdir(parents=True, exist_ok=True)
                tmp = P.tmp_path(f)
                tmp.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
                tmp.replace(f)
            finally:
                _touch["running"] = False
        threading.Thread(target=go, daemon=True).start()
    return cache.get("people", [])


def remember(kind, key, back=False):
    st = load_state()
    st.setdefault(kind, {})[key] = date.today().isoformat()
    if back:
        st[kind].pop(key, None)
    old = (date.today() - timedelta(days=60)).isoformat()
    st[kind] = {k: v for k, v in st[kind].items() if v >= old}
    save_state(st)


def draft(sh, to, subject, body, account=""):
    f = tmp_json({"items": [{"to": to, "subject": subject, "body": body, **({"account": account} if account else {})}]})
    try:
        return sh(["run", "draft", str(f)], 120)
    finally:
        f.unlink(missing_ok=True)


def tg_link(sh, chat_id, text):
    f = tmp_json({"items": [{"chat_id": chat_id, "text": text}]})
    try:
        r = sh(["run", "tg", "links", str(f)], 120)
    finally:
        f.unlink(missing_ok=True)
    links = r.get("links") if isinstance(r, dict) else None
    return {"link": links[0]["link"]} if links else {"error": (r or {}).get("error") or "чат не нашёлся"}


def saved(r):
    """Черновик лёг в Почту? Ответ mail_draft.js: drafts_saved и skipped с причиной."""
    if not isinstance(r, dict) or r.get("error"):
        return False, (r or {}).get("error", "Почта не ответила")
    if r.get("drafts_saved"):
        return True, ""
    why = (r.get("skipped") or [{}])[0].get("why", "черновик не сохранился")
    return why.startswith("черновик с этой темой уже есть"), why


def leader_api(name, body, sh):
    import leader as L
    if name == "silent":
        return silent(sh, bool(body.get("refresh")))
    if name == "silent_hide":
        remember("silent_hide", str(body.get("key", "")))
        return {"ok": True}
    if name == "open_url":  # только ссылки t.me с готовым текстом: открывается Telegram, отправляет владелец
        url = str(body.get("url", ""))
        if not url.startswith("https://t.me/"):
            return {"error": "открываю только ссылки Telegram"}
        if brief.PLATFORM == "mac":
            subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True}
    if name == "nudge":
        x = body.get("item") or {}
        text = L.nudge_text(x, owner_name())
        if x.get("via") == "tg":
            r = tg_link(sh, x.get("chat_id"), text)
        else:
            subj = x.get("subject", "")
            subj = subj if re.match(r"^\s*(re|ответ)\s*:", subj, re.I) else "Re: " + subj
            ok, why = saved(draft(sh, x.get("to") or [], subj, text, x.get("account", "")))
            r = {"draft": True} if ok else {"error": why}
        if not r.get("error"):
            remember("nudged", str(x.get("key", "")))
        return {**r, "text": text}
    if name == "delegate":
        t, pid = body.get("task") or {}, str(body.get("person", ""))
        p = book().get(pid) if pid else None
        if not p:
            return {"error": "человек не найден в справочнике"}
        title, due = (t.get("title") or "").strip(), str(body.get("due") or "")[:10]
        text = L.delegate_text(title, p["name"], due, str(body.get("note") or ""), owner_name())
        out = {"text": text}
        if p.get("emails"):
            ok, why = saved(draft(sh, p["emails"][:1], title, text))
            out["draft"] = ok
            if not ok:
                out["draft_error"] = why
        new_title = f"{L.surname(p['name'])}: {title}"
        if t.get("id") and board_can_update():
            r = update(sh, [{"id": t["id"], "list": WAITING, "title": new_title, **({"due": due} if due else {})}])
            out["task"] = not (r.get("error") or r.get("not_found") or r.get("failed"))
        else:
            r = add(sh, {"title": new_title, "list": WAITING, "due": due})
            out["task"] = not r.get("error")
        f = tmp_json({"items": [{"what": title, "owner": pid, "to": "me", "due": due, "key": f"ui:delegate:{t.get('id') or title}",
                                 "task": {"system": bound(brief.load_profile(), "tasks"), "list": WAITING, "title": new_title, "id": t.get("id", "")},
                                 "source": {"kind": "поручение", "title": "окно Огонька", "date": date.today().isoformat()}}]})
        try:
            r = sh(["run", "commitments", "add", str(f)], 60)
        finally:
            f.unlink(missing_ok=True)
        out["promise"] = isinstance(r, dict) and not r.get("error")
        return out
    if name == "move_meeting":
        e = body.get("event") or {}
        to = e.get("organizer_email") or ""
        if not to:
            return {"error": "у встречи нет адреса организатора"}
        text = L.move_text(e, owner_name())
        ok, why = saved(draft(sh, [to], "Перенос: " + e.get("title", ""), text))
        return {"draft": True, "text": text} if ok else {"error": why, "text": text}
    return {"error": f"нет такого действия: {name}"}


def board_can_update():
    p = brief.load_profile()
    return "tasks" in {c for c, _ in brief.bound_pairs(p)} and bound(p, "tasks") == "apple-reminders"

