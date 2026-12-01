# -*- coding: utf-8 -*-
"""Два документа из того, что Огонёк уже знает: пакет передачи дел заместителю и отчёт наверх за неделю.

Пакет: всё открытое на время отсутствия, кто кому что должен, встречи и сроки, что повисло с созвонов,
с кем из важных людей пора выйти на связь. Отчёт: что сделано, какие решения приняты, что сдвинулось,
риски и кто из команды не выполнил обещанное. Оба собираются без модели из доски окна, реестра обязательств
и протоколов; владелец правит и отправляет сам. Файлы в рабочей папке: «Передача/…», «Отчёты/…».
"""
import re
from datetime import date, timedelta

LINES = 15   # пунктов в разделе, остальное числом


def ddmm(d):
    return f"{d[8:10]}.{d[5:7]}" if d and len(d) >= 10 else ""


def period(a, b):
    return f"{ddmm(a)}–{ddmm(b)}" if a != b else ddmm(a)


def section(title, rows, empty=""):
    if not rows:
        return [f"## {title}", empty, ""] if empty else []
    out = [f"## {title}"] + [f"- {r}" for r in rows[:LINES]]
    if len(rows) > LINES:
        out.append(f"- и ещё {len(rows) - LINES}")
    return out + [""]


def bare(t):
    """Название без приставки «Кто: », если это тот же человек, что в поле who: «Okko (Седова): …» тоже."""
    m = re.match(r"^([^:]{2,40}):\s+(.+)$", t.get("title", ""))
    last = re.sub(r"\W", "", m.group(1).split()[-1]).lower() if m else ""
    return m.group(2) if last and t.get("who") and last[:4] in t["who"].lower() else t.get("title", "")


def task_line(t, today):
    who = t.get("who") or ""
    due = t.get("due") or ""
    when = (f"просрочено с {ddmm(due)}" if due and due < today else f"до {ddmm(due)}" if due else "без срока") \
        + (f" {t['time']}" if t.get("time") and due >= today else "")
    o = t.get("origin") or {}
    src = o.get("label") or ""
    what = f"{who}: {bare(t)}" if who and t.get("waiting") else bare(t)
    parts = [what, when] + ([f"для {who}"] if who and not t.get("waiting") else []) + ([f"откуда: {src}"] if src else [])
    return " · ".join(parts)


def meeting_line(e):
    who = ", ".join((e.get("people") or [])[:5]) + (f" и ещё {len(e['people']) - 5}" if len(e.get("people") or []) > 5 else "")
    link = (e.get("links") or [""])[0]
    return " · ".join(x for x in (f"{ddmm(e['start'][:10])} {e['start'][11:16]}", e.get("title", ""), who,
                                  f"собирает {e['organizer']}" if e.get("organizer") and not e.get("i_organize") else "", link) if x)


def handover(board, owner, to, start, end, unowned=(), touch=(), meetings=None):
    """Пакет передачи дел на дни start..end (ISO): заместителю видно всё, что без владельца может потеряться."""
    today = board.get("today") or date.today().isoformat()
    ts = [t for t in board.get("tasks") or [] if not t.get("done")]
    mine = sorted([t for t in ts if not t.get("waiting") and t.get("due") and t["due"] <= end],
                  key=lambda t: (t["due"], t.get("time") or "99"))
    theirs = sorted([t for t in ts if t.get("waiting")], key=lambda t: t.get("due") or "9999")
    undated = [t for t in ts if not t.get("waiting") and not t.get("due") and t.get("who")]
    prom = board.get("promises") or []
    we = [p for p in prom if p.get("mine") and not any(p.get("id") == (t.get("promise") or {}).get("id") for t in ts)]
    they = [p for p in prom if not p.get("mine") and not any(p.get("id") == (t.get("promise") or {}).get("id") for t in ts)]
    ms = [e for e in (meetings if meetings is not None else board.get("meetings") or [])
          if start <= (e.get("start") or "")[:10] <= end and not e.get("all_day") and not e.get("canceled")
          and e.get("my_status") != "отклонил"]
    head = [f"# Передача дел: {period(start, end)}", "",
            f"От: {owner}" + (f". Кому: {to}" if to else ""),
            f"Собрано {ddmm(today)} Огоньком из задач, календаря, реестра обещаний и протоколов созвонов.", ""]
    body = []
    body += section("Сроки на эти дни и просроченное", [task_line(t, today) for t in mine], "Сроков на эти дни нет.")
    body += section("Встречи", [meeting_line(e) for e in sorted(ms, key=lambda e: e["start"])],
                    "Встреч на эти дни в календаре нет.")
    body += section("Нам должны", [task_line(t, today) for t in theirs]
                    + [f"{p.get('who') or ''}: {p.get('what', '')}" + (f" · до {ddmm(p['due'])}" if p.get("due") else "") for p in they])
    body += section("Мы обещали, без задачи", [f"{p.get('who') or ''}: {p.get('what', '')}" + (f" · до {ddmm(p['due'])}" if p.get("due") else "")
                                              for p in we])
    body += section("Обещано людям, без срока", [task_line(t, today) for t in undated])
    body += section("Повисло с созвонов: нет исполнителя или срока",
                    [f"{x['what']} · {x['why']} · {x['meeting']}, {ddmm(x['date'])}" for x in unowned if x.get("why") != "ваша, нет в задачах"])
    body += section("С кем выйти на связь", [f"{x['name']}" + (f" ({x['about']})" if x.get("about") else "") + f": {x['text']}"
                                             + (f", последний раз {x['last']['how']} {ddmm(x['last']['date'])}" if x.get("last") else "")
                                             for x in touch if x.get("due") or (x.get("since") is not None and x["since"] + (date.fromisoformat(end) - date.fromisoformat(today)).days >= x["days"])])
    return "\n".join(head + body).rstrip() + "\n"


def weekly(board, protos, start, end, unowned=(), team=()):
    """Отчёт наверх за дни start..end: сделано, решения, сдвинулось, риски, команда. Черновик, правит владелец."""
    today = board.get("today") or date.today().isoformat()
    done = [t for t in board.get("done") or [] if start <= (t.get("done") or "")[:10] <= end and t.get("list") != "Брифинг"]
    ts = [t for t in board.get("tasks") or [] if not t.get("done")]
    late_mine = sorted([t for t in ts if not t.get("waiting") and t.get("due") and t["due"] < today], key=lambda t: t["due"])
    late_theirs = sorted([t for t in ts if t.get("waiting") and t.get("due") and t["due"] < today], key=lambda t: t["due"])
    week = [p for p in protos if start <= (p.get("date") or "") <= end]
    decs = [f"{d['text']} ({p['title']}, {ddmm(p['date'])})" for p in week for d in p.get("decisions") or []]
    opens = [f"{q['text']} ({p['title']}, {ddmm(p['date'])})" for p in week for q in p.get("open") or []]
    by_who = {}
    for t in done:
        by_who.setdefault(t.get("who") or "", []).append(t)
    did = [bare(t) + (f" · для {t['who']}" if t.get("who") and not t.get("waiting") else f" · от {t['who']}" if t.get("who") else "")
           for t in sorted(done, key=lambda t: t.get("done") or "")]
    old = lambda t: (date.fromisoformat(today) - date.fromisoformat(t["due"])).days >= 7  # noqa: E731
    n_old = sum(1 for t in late_mine if old(t))
    many = n_old % 10 != 1 or n_old % 100 == 11
    few = 2 <= n_old % 10 <= 4 and not 12 <= n_old % 100 <= 14
    risks = [f"{n_old} {'моих дела' if few else 'моих дел' if many else 'моё дело'} просрочен{'ы' if many else 'о'} больше недели"] if n_old else []
    risks += [(f"{t['who']}: " if t.get("who") else "") + f"{bare(t)} · не сделано с {ddmm(t['due'])}" for t in late_theirs if old(t)]
    risks += [f"{x['what']} · {x['why']} · {x['meeting']}, {ddmm(x['date'])}" for x in unowned
              if x.get("why") in ("нет исполнителя", "исполнитель: «команда»", "исполнитель не определён", "вопрос без хозяина")]
    head = [f"# Отчёт за {period(start, end)}", "",
            f"Черновик собран {ddmm(today)} из задач, протоколов созвонов и реестра обещаний. Поправьте и отправьте сами.", ""]
    body = []
    body += section(f"Сделано: {len(done)}", did, "Закрытых задач за эти дни нет.")
    body += section("Решения", decs)
    body += section("Сдвинулось: мои сроки", [f"{bare(t)} · срок был {ddmm(t['due'])}" + (f" · для {t['who']}" if t.get("who") else "") for t in late_mine])
    body += section("Сдвинулось: не выполнили для нас", [(f"{t['who']}: " if t.get("who") else "") + f"{bare(t)} · срок был {ddmm(t['due'])}"
                                                         for t in late_theirs])
    body += section("Риски", risks)
    body += section("Открытые вопросы с созвонов", opens)
    body += section("Команда: обещания в срок", [f"{x['name']}: {x['text']}" for x in team if x.get("total")])
    return "\n".join(head + body).rstrip() + "\n"


def week_bounds(today=None, days=7):
    today = today or date.today()
    return (today - timedelta(days=days - 1)).isoformat(), today.isoformat()
