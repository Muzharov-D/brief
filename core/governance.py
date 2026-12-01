# -*- coding: utf-8 -*-
"""Управление Огоньком в компании: подтверждения действий, происхождение файлов, отзыв доступа к источнику,
метрики пилота, пакет для поддержки и описание для службы безопасности.

Модуль получает ссылку на ядро (brief.py) аргументом B: так он пользуется теми же путями, журналом и запуском
коннекторов, что и ядро, и не тянет его код в себя.
"""
import json
import os
import re
import threading
import shutil
import sys
import time
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

PENDING_DAYS = 7          # сколько ждёт подтверждения действие, потом считается просроченным
OWNER_WORDS_HOURS = 6     # «подтверди N» владельца действует, если он написал это боту за последние часы
SKIP = {"Журнал", ".tmp", "Записи"}
# возможность коннектора и как называется такой источник в поле source.kind реестра обязательств
KIND = {"mail": "mail", "tg": "tg", "calls": "call", "calendar": "calendar", "voice": "voice"}
# какие признаки людей пришли из какого коннектора и как источник подписан в вопросах о людях
PEOPLE_FIELDS = {"telegram": (["tg_ids", "tg_usernames"], {"tg"}), "bitrix24": (["bitrix_ids"], {"bitrix"})}


def dumps(x):
    return json.dumps(x, ensure_ascii=False, indent=1)


def read_json(f, default):
    try:
        return json.loads(Path(f).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(f, data):
    f = Path(f)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f"{f.name}.{os.getpid()}-{threading.get_ident()}.tmp")  # агенты пишут одновременно
    tmp.write_text(dumps(data), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(f)


def audit_rows(B, since):
    """Строки журнала аудита начиная с момента since (datetime)."""
    rows = []
    d = since.date()
    while d <= date.today():
        f = B.AUDIT / f"{d:%Y-%m-%d}.jsonl"
        if f.exists():
            for line in f.read_text(encoding="utf-8").splitlines():
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("at", "") >= since.isoformat(timespec="seconds"):
                    rows.append(r)
        d += timedelta(days=1)
    return rows


# ---------------------------------------------------------------- подтверждения

def approvals_file(B):
    return B.STATE / "approvals.json"


def describe(cap, sub, args):
    """Что именно агент хочет сделать, коротко и по-человечески: это владелец увидит в «подтверди N»."""
    data = None
    for a in args:
        f = Path(a)
        if f.is_file():
            text = f.read_text(encoding="utf-8", errors="replace")
            try:
                data = json.loads(text)
            except ValueError:
                data = text
            break
    what = f"{cap} {sub}".strip()
    if isinstance(data, dict):
        items = data.get("items") if isinstance(data.get("items"), list) else None
        if items:
            names = [str(x.get("title") or x.get("what") or x.get("subject") or "")[:80] for x in items if isinstance(x, dict)]
            return f"{what}: " + "; ".join(n for n in names if n)[:400]
        to = data.get("to") or data.get("recipients") or ""
        subj = data.get("subject") or data.get("title") or ""
        if to or subj:
            return f"{what}: {', '.join(to) if isinstance(to, list) else to} «{subj}»".strip()
        return f"{what}: " + json.dumps(data, ensure_ascii=False)[:300]
    if isinstance(data, str):
        return f"{what}: " + data.strip().replace("\n", " ")[:300]
    rest = [a for a in args if a != sub]
    return f"{what} " + " ".join(rest)[:300]


def queue(B, cap, cid, sub, rest, p):
    """Действие, которое по политике делается только с согласия владельца: не выполняем, а ставим в очередь.
    Входные файлы копируются, чтобы агент не мог подменить содержимое после согласия."""
    st = read_json(approvals_file(B), {"next": 1, "items": []})
    n = st.get("next", 1)
    st["next"] = n + 1
    box = B.STATE / "approvals" / str(n)
    box.mkdir(parents=True, exist_ok=True)
    args = []
    for a in rest:
        f = Path(a).expanduser()
        f = f if f.is_absolute() else B.base_workspace(p) / f
        if f.is_file():
            dst = box / f.name
            shutil.copy2(f, dst)
            args.append(str(dst))
        else:
            args.append(a)
    what = describe(cap, sub, args)
    st["items"].append({"n": n, "cap": cap, "connector": cid, "sub": sub, "args": args, "what": what,
                        "agent": os.environ.get("BRIEF_AGENT", ""), "created": datetime.now().isoformat(timespec="seconds"),
                        "status": "ждёт"})
    write_json(approvals_file(B), st)
    B.audit("ждёт_подтверждения", cap=cap, connector=cid, n=n, args=[a if len(a) < 80 else a[:77] + "…" for a in rest[:3]])
    return 0, json.dumps({
        "ok": True, "ждёт_подтверждения": n, "что": what,
        "как_подтвердить": f"не выполнено: по политике компании это делается только после согласия владельца. "
                           f"Одной строкой сообщи ему: «Ждёт подтверждения {n}: {what}. Ответьте «подтверди {n}» или «отмена {n}»». "
                           "Сам не подтверждай и не повторяй команду."}, ensure_ascii=False), ""


NUM_WORDS = {"один": 1, "одну": 1, "первое": 1, "первый": 1, "два": 2, "две": 2, "второе": 2, "три": 3, "третье": 3,
             "четыре": 4, "пять": 5, "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10, "одиннадцать": 11,
             "двенадцать": 12, "тринадцать": 13, "четырнадцать": 14, "пятнадцать": 15, "шестнадцать": 16,
             "семнадцать": 17, "восемнадцать": 18, "девятнадцать": 19, "двадцать": 20}


def digits(text):
    """Голосовое расшифровывается словами («подтверди четыре»): числа до двадцати переводим в цифры."""
    return re.sub(r"[а-яё]+", lambda m: str(NUM_WORDS.get(m.group(0).lower(), m.group(0))), text, flags=re.I)


def owner_said(B, word, n):
    """Владелец сам написал боту «подтверди N» («отмена N») за последние часы. Пересланное не считается."""
    rx = re.compile(rf"(?<!\w){word}\w*\s*№?\s*{n}(?!\d)", re.I)
    cutoff = time.time() - OWNER_WORDS_HOURS * 3600
    for m in read_json(B.STATE / "voice-recent.json", []):
        if m.get("t", 0) >= cutoff and not m.get("forwarded") and rx.search(digits(m.get("text", ""))):
            return True
    return False


def approvals(B, rest, p):
    sub = rest[0] if rest else "list"
    st = read_json(approvals_file(B), {"next": 1, "items": []})
    old = (datetime.now() - timedelta(days=PENDING_DAYS)).isoformat(timespec="seconds")
    for x in st["items"]:
        if x["status"] == "ждёт" and x["created"] < old:
            x["status"] = "просрочено"
    if sub == "list":
        return 0, dumps({"ждут": [{k: x[k] for k in ("n", "what", "agent", "created")} for x in st["items"] if x["status"] == "ждёт"],
                         "как": "владелец отвечает «подтверди N» или «отмена N»; без агента: brief run approvals confirm N"})
    if sub not in ("confirm", "reject") or len(rest) < 2 or not rest[1].isdigit():
        return 1, dumps({"error": "approvals list | confirm N | reject N"})
    n = int(rest[1])
    x = next((i for i in st["items"] if i["n"] == n), None)
    if not x:
        return 1, dumps({"error": f"нет действия {n}"})
    if x["status"] != "ждёт":
        return 1, dumps({"error": f"действие {n} уже не ждёт: {x['status']}"})
    agent = os.environ.get("BRIEF_AGENT")
    word = "подтверд" if sub == "confirm" else "отмен"
    if agent and not owner_said(B, word, n):
        B.audit("отказ", cap="approvals", args=[sub, str(n)], why="нет слов владельца")
        return 1, dumps({"error": f"владелец не писал «{'подтверди' if sub == 'confirm' else 'отмена'} {n}»: "
                                  "подтвердить или отменить может только он сам"})
    x["by"] = f"владелец через {agent}" if agent else "владелец"
    x["at"] = datetime.now().isoformat(timespec="seconds")
    if sub == "reject":
        x["status"] = "отменено"
        write_json(approvals_file(B), st)
        B.audit("отклонено", cap=x["cap"], n=n)
        return 0, dumps({"ok": True, "n": n, "status": "отменено"})
    os.environ["BRIEF_APPROVED"] = str(n)
    try:
        code, out, _ = B.run_one(x["cap"], x["connector"], x["args"], p, 600)
    finally:
        os.environ.pop("BRIEF_APPROVED", None)
    x["status"] = "выполнено" if code == 0 else "ошибка"
    x["result"] = out[:500]
    write_json(approvals_file(B), st)
    B.audit("подтверждено", cap=x["cap"], n=n, code=code)
    try:
        res = json.loads(out)
    except ValueError:
        res = out[:2000]
    return code, dumps({"n": n, "status": x["status"], "что": x["what"], "ответ": res})


# ---------------------------------------------------------------- происхождение файлов

def connectors_used(B, agent, t0):
    """Какие коннекторы агент вызывал с момента t0: из них взяты данные, которые он записал."""
    since = datetime.fromtimestamp(t0)
    return sorted({r["connector"] for r in audit_rows(B, since)
                   if r.get("agent") == agent and r.get("event") == "run" and r.get("connector") not in (None, "ядро")})


def provenance(B, agent, t0, ws):
    """После запуска агента: какие файлы рабочей папки он изменил и из каких источников брал данные.
    По этому при отзыве доступа находятся файлы, сделанные из данных источника."""
    used = connectors_used(B, agent, t0)
    if not used or not ws.exists():
        return []
    f = B.STATE / "provenance.json"
    prov = read_json(f, {})
    changed = []
    for x in ws.rglob("*"):
        if not x.is_file() or x.relative_to(ws).parts[0] in SKIP or x.stat().st_mtime < t0 - 1:
            continue
        rel = str(x.relative_to(ws))
        row = prov.setdefault(rel, {"sources": [], "agents": []})
        row["sources"] = sorted(set(row["sources"]) | set(used))
        row["agents"] = sorted(set(row["agents"]) | {agent})
        row["at"] = datetime.now().isoformat(timespec="seconds")
        changed.append(rel)
    if changed:
        write_json(f, prov)
    return changed


# ---------------------------------------------------------------- отзыв доступа

def revoke(B, target, p, why="владелец"):
    """Отозвать доступ к источнику: коннектор (bitrix24, telegram…) или возможность (mail, tg…).
    Источник отключается в профиле; файлы, сделанные из его данных, уходят из рабочей папки в архив
    (не удаляются); обязательства из него перестают использоваться; признаки людей из него стираются."""
    specs = B.connectors()
    if target in specs:
        cids = [target]
    else:
        cids = [c for c, s in specs.items() if target in (s.get("provides") or {})]
        if not cids:
            return {"error": f"нет такого источника: {target}"}
    caps = sorted({c for cid in cids for c in (specs[cid].get("provides") or {})})
    kinds = {KIND[c] for c in caps if c in KIND}
    ws = B.base_workspace(p)
    stamp = f"{datetime.now():%Y-%m-%d-%H%M}-{target}"
    arch = B.STATE / "отозвано" / stamp
    prov_f = B.STATE / "provenance.json"
    prov = read_json(prov_f, {})
    moved = []
    for rel, row in list(prov.items()):
        if not set(row.get("sources") or []) & set(cids):
            continue
        src = ws / rel
        if src.is_file():
            dst = arch / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            moved.append(rel)
        del prov[rel]
    write_json(prov_f, prov)
    # копии содержимого, которые коннектор держит у себя: голосовые и их расшифровки, записи созвонов
    tg_data = Path(p.get("telegram_data") or (B.DATA / "telegram"))
    caches = {"voice-whisper": [tg_data / "voice"], "calls-windows": [ws / "Записи"]}
    for cid in cids:
        for c in caches.get(cid, []):
            if c.exists():
                dst = arch / "данные коннектора" / cid / c.name
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(c), str(dst))
                moved.append(f"{cid}: {c.name}/")
    if arch.exists():
        os.chmod(arch, 0o700)

    sys.path.insert(0, str(B.CORE))
    import people  # noqa: E402
    import commitments  # noqa: E402
    book = people.Book(ws, p.get("name", ""))
    fields, sources = [], set(kinds)
    for cid in cids:
        f, s = PEOPLE_FIELDS.get(cid, ([], set()))
        fields += f
        sources |= s
    cleared = book.revoke(fields, sources)
    reg = commitments.Registry(ws, book)
    hit = reg.revoke(cids, kinds)
    book.save()
    reg.save()

    conns = p.get("connectors") or {}
    unbound = []
    for cap, v in list(conns.items()):
        lst = v if isinstance(v, list) else [v]
        keep = [c for c in lst if c not in cids]
        if keep != lst:
            unbound.append(cap)
            if keep:
                conns[cap] = keep if isinstance(v, list) else keep[0]
            else:
                del conns[cap]
    if unbound:
        p["connectors"] = conns
        B.save_profile(p)
    shutil.rmtree(B.STATE / "masked", ignore_errors=True)  # копии с метками собираются заново
    log = read_json(B.STATE / "revoked.json", [])
    entry = {"at": datetime.now().isoformat(timespec="seconds"), "target": target, "connectors": cids, "why": why,
             "files": len(moved), "archive": str(arch) if moved else "", "commitments": hit, "people_ids": cleared,
             "unbound": unbound}
    log.append(entry)
    write_json(B.STATE / "revoked.json", log)
    B.audit("отзыв", target=target, connectors=cids, why=why, files=len(moved), commitments=len(hit))
    return entry


def policy_sync(B, p):
    """Компания убрала источник из разрешённых: отозвать его, как если бы владелец отозвал сам, и сообщить.
    Уже отозванное второй раз не трогаем; если источник снова разрешили, данные из архива не возвращаются."""
    pol = B.get_policy()
    f = B.STATE / "sources.json"
    st = read_json(f, {"revoked": []})
    done = []
    for cap, cid in B.bound_pairs(p):
        if not pol.source_allowed(cap, cid) and cid not in st["revoked"]:
            entry = revoke(B, cid, p, why="политика компании")
            st["revoked"].append(cid)
            done.append(entry)
    allowed_again = [c for c in st["revoked"] if all(pol.source_allowed(cap, c) for cap in (B.connectors().get(c, {}).get("provides") or {}))]
    st["revoked"] = [c for c in st["revoked"] if c not in allowed_again]
    st["checked"] = datetime.now().isoformat(timespec="seconds")
    write_json(f, st)
    return done


# ---------------------------------------------------------------- метрики

def report(B, days, p):
    """Метрики пилота за период: справки к встречам, протоколы, обязательства, люди, политика, надёжность."""
    since = datetime.now() - timedelta(days=days)
    rows = audit_rows(B, since)
    ws = B.base_workspace(p)

    def files(folder):
        d = ws / folder
        return [x for x in d.rglob("*.md") if x.stat().st_mtime >= since.timestamp()] if d.exists() else []

    runs = {}
    starts = {}
    for r in rows:
        a = r.get("agent", "")
        if r.get("event") == "start" and not r.get("dry"):
            starts[a] = datetime.fromisoformat(r["at"])
        if r.get("event") == "finish" and not r.get("dry"):
            x = runs.setdefault(a, {"ok": 0, "fail": 0, "minutes": []})
            x["ok" if r.get("ok") else "fail"] += 1
            if r.get("ok") and a in starts:
                x["minutes"].append((datetime.fromisoformat(r["at"]) - starts.pop(a)).total_seconds() / 60)

    reg = read_json(ws / "Обязательства/реестр.json", {}).get("items", [])
    s0 = since.isoformat(timespec="seconds")
    new = [x for x in reg if x.get("added", "") >= s0]
    done = [x for x in reg if x.get("status") == "done" and str(x.get("done_at", "")) >= s0[:10]]
    ontime = [x for x in done if not x.get("due") or str(x.get("done_at", ""))[:10] <= x["due"]]
    by_owner = [x for x in done if x.get("how")]
    overdue = [x for x in reg if x.get("status") == "open" and x.get("due") and x["due"] < date.today().isoformat()]
    book = read_json(ws / "Люди/справочник.json", {})
    qs = [q for q in book.get("questions", []) if q.get("created", "") >= s0[:10]]

    def count(ev, **kw):
        return sum(1 for r in rows if r.get("event") == ev and all(r.get(k) == v for k, v in kw.items()))

    prep = runs.get("meeting-prep", {"ok": 0, "fail": 0, "minutes": []})
    # пропущенные поручения владелец вписывает сам в Отчёты/пропущено.md строками «- 28.11 что пропущено»
    missed = 0
    mf = ws / "Отчёты" / "пропущено.md"
    if mf.exists():
        for line in mf.read_text(encoding="utf-8").splitlines():
            d = re.match(r"^\s*[-*]\s*(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?", line)
            if not d:
                continue
            try:
                day = date(int(d.group(3) or date.today().year), int(d.group(2)), int(d.group(1)))
            except ValueError:
                continue
            if day >= since.date():
                missed += 1
    m = {
        "период": f"{since:%d.%m.%Y} – {datetime.now():%d.%m.%Y}",
        "справки_к_встречам": len(files("Подготовка")),
        "время_подготовки_справки_мин": round(sum(prep["minutes"]) / len(prep["minutes"]), 1) if prep["minutes"] else None,
        "протоколы_созвонов": len(files("Созвоны")),
        "полнота_поручений": (f"{round(100 * len(new) / (len(new) + missed))}% (найдено {len(new)}, пропущено {missed})"
                              if new or missed else "нет данных"),
        "обязательства": {"найдено": len(new), "выполнено": len(done), "в_срок": len(ontime),
                          "закрыто_владельцем_вручную": len(by_owner), "просрочено_сейчас": len(overdue),
                          "снято": sum(1 for x in reg if x.get("status") == "dropped" and str(x.get("dropped_at", "")) >= s0[:10]),
                          "отозвано": sum(1 for x in reg if x.get("status") == "revoked"),
                          "проверить": sum(1 for x in reg if x.get("status") == "check")},
        "люди": {"в_справочнике": len(book.get("people", [])), "вопросов_задано": len(qs),
                 "отвечено": sum(1 for q in qs if q.get("status") != "open")},
        "политика": {"отказов": count("отказ"), "ждали_подтверждения": count("ждёт_подтверждения"),
                     "подтверждено": count("подтверждено"), "отменено": count("отклонено"),
                     "скрыто_записей": sum(r.get("hidden", 0) for r in rows),
                     "обезличено_значений": sum(r.get("masked", 0) for r in rows)},
        "агенты": {a: {"успешно": x["ok"], "сбоев": x["fail"]} for a, x in sorted(runs.items()) if a != "человек"},
    }
    lines = [f"# Метрики Огонька: {m['период']}", "",
             "Считается на этом компьютере по журналу действий и реестрам. Содержимое писем и сообщений не используется.", "",
             "## Встречи", f"- Справок к встречам: {m['справки_к_встречам']}",
             f"- Среднее время, за которое агент готовит справку: {m['время_подготовки_справки_мин'] or 'нет данных'} мин",
             f"- Протоколов созвонов: {m['протоколы_созвонов']}", "",
             f"## Полнота поручений: {m['полнота_поручений']}",
             "Пропущенное владелец вписывает в «Отчёты/пропущено.md» строками «- 28.11 что пропущено».", "",
             "## Обязательства"] + [f"- {k.replace('_', ' ').capitalize()}: {v}" for k, v in m["обязательства"].items()] + [
             "", "## Люди"] + [f"- {k.replace('_', ' ').capitalize()}: {v}" for k, v in m["люди"].items()] + [
             "", "## Политика компании"] + [f"- {k.replace('_', ' ').capitalize()}: {v}" for k, v in m["политика"].items()] + [
             "", "## Надёжность агентов"] + [f"- {a}: успешно {x['успешно']}, сбоев {x['сбоев']}" for a, x in m["агенты"].items()] + [
             "", "Полноту найденных поручений проверяет владелец: раз в неделю сравнить «Обязательства/Открытые.md» "
                 "со своим списком и записать пропущенное в «Отчёты/пропущено.md» (порядок в docs/Внедрение.md)."]
    out = ws / "Отчёты" / f"метрики-{date.today():%Y-%m-%d}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    m["файл"] = str(out)
    return m


# ---------------------------------------------------------------- для службы безопасности

def security_text(B, p):
    pol = B.get_policy()
    d = pol.data
    rt = p.get("runtime") or {"kind": "codex"}
    chain = [rt] + ([p["fallback_runtime"]] if (p.get("fallback_runtime") or {}).get("kind") else [])
    conns = B.bound_pairs(p)
    specs = B.connectors()
    lines = ["# Огонёк: что и куда уходит", "",
             f"Составлено {datetime.now():%d.%m.%Y %H:%M} на этом компьютере командой `brief policy`.", "",
             "## Политика компании", f"- {pol.summary()}", ""]
    lines += ["## Источники данных", "Огонёк читает только подключённые источники и только на этом компьютере."]
    for cap, cid in conns:
        ok = pol.source_allowed(cap, cid)
        s = specs.get(cid, {})
        lines.append(f"- {s.get('title', cid)} ({cap}): {'разрешён' if ok else 'ЗАПРЕЩЁН политикой, не используется'}"
                     + (f". {s.get('data')}" if s.get("data") else ""))
    if pol.hide:
        lines.append(f"- Скрываются целиком записи, где есть: {', '.join(r.pattern for r in pol.hide)}")
    lines += ["", "## Модели"]
    for r in chain:
        ext = pol.external(r)
        lines.append(f"- {B.runtime_name(r)}: {'внешняя (данные уходят провайдеру модели)' if ext else 'внутренняя или на этом компьютере'}"
                     + ("" if pol.model_allowed(r) else ", ЗАПРЕЩЕНА политикой")
                     + (", известные значения заменяются метками" if pol.mask_needed(r) else ", без обезличивания"))
        if r.get("kind") in ("claude", "codex"):
            lines.append("  ВНИМАНИЕ: это личная подписка сотрудника (Claude Pro/Max или ChatGPT), а не договор компании с "
                         "провайдером. Данные обрабатываются на условиях для частных лиц; хранение и использование для "
                         "обучения зависят от настроек личного аккаунта, компания их не контролирует. Для рабочих данных "
                         "нужен корпоративный договор с провайдером или модель внутри компании (models.internal); "
                         "запретить подписки: убрать claude и codex из models.allow.")
    mc = pol.mask_cfg()
    lines += ["", "## Что уходит в модель",
              "Текст писем, сообщений, встреч, задач и записей созвонов, который нужен агенту для его работы, "
              "и файлы рабочей папки. Модель не видит ключей, паролей и файлов вне рабочей папки.",
              "При обезличивании вместо известных значений уходят постоянные метки: "
              + ", ".join(n for n, on in (("имена людей из справочника и из полей отправителя, получателей и участников", mc["names"]), ("адреса почты и телефоны", mc["contacts"]),
                                          ("номера карт, паспортов, СНИЛС, ИНН, счетов", mc["numbers"]),
                                          (f"слова из списка компании ({len(mc['words'])})", bool(mc["words"]))) if on)
              + ". Таблица меток хранится только на этом компьютере (~/.brief/data/mask.json, доступ только владельцу).",
              "Это не полное обезличивание: суммы, даты, темы писем, названия компаний (кроме списка mask.words) и люди, "
              "названные только в тексте или одним словом, уходят как есть.",
              "", "## Действия"]
    acts = d.get("actions") or {}
    for cap, cid in conns:
        w = (specs.get(cid, {}).get("writes") or {}).get(cap)
        if not w:
            continue
        for sub in (w if "*" not in w else ["*"]):
            mode = pol.action(cap, "" if sub == "*" else sub)
            lines.append(f"- {cap} {sub}: " + {"auto": "агент делает сам", "confirm": "только после «подтверди N» владельца",
                                                "deny": "запрещено"}[mode])
    if not acts:
        lines.append("- Политика действий не задана: агенты делают то, что описано в их инструкциях. Отправка писем от имени "
                     "владельца не предусмотрена: письма остаются черновиками.")
    lines += ["", "## Уведомления"] + [f"- {n}: {'разрешено' if pol.notify_allowed(k) else 'выключено политикой'}"
                                        for k, n in (("telegram", "бот Telegram владельца"), ("computer", "уведомления на компьютере"),
                                                     ("miniapp", "мини-приложение в Telegram (зашифрованный ящик)"))]
    if pol.notify_allowed("telegram") and "telegram" in {c for _, c in conns}:
        lines.append("- Сообщения в бот Telegram (брифинги, справки, ответы) идут через серверы Telegram в обычном "
                     "облачном чате, без сквозного шифрования: это рабочие данные за пределами компании. "
                     "Выключить: notify.telegram = false.")
    if pol.notify_allowed("miniapp"):
        lines.append("- Мини-приложение: данные дня шифруются на этом компьютере (AES-256-GCM), ключ только у владельца "
                     "(в адресе кнопки бота и в телефоне); зашифрованный ящик хранится у облачного провайдера Vercel "
                     "(регион Франкфурт). Выключить: notify.miniapp = false.")
    lines += ["", "## Где хранится",
              f"- Рабочая папка: {B.base_workspace(p)} (доступ только владельцу компьютера)",
              f"- Настройки, журнал действий, служебные данные: {B.HOME}",
              f"- Журнал действий: {B.AUDIT} (кто, какой источник и команда, когда, сколько данных; без содержимого, "
              "поисковых слов, адресов и имён файлов). Журнал лежит на компьютере сотрудника, в систему мониторинга "
              "компании не выгружается, сотрудник может его удалить",
              f"- Ключи и данные входа (бот и вход в Telegram, Битрикс24, ключ мини-приложения): файлами в {B.HOME / 'data'} "
              f"и {B.HOME / 'secrets'}, доступ только владельцу компьютера (права 600 и 700). В связку ключей системы "
              "они не переносятся: фоновые агенты не должны зависеть от разблокированной связки",
              f"- Шифрование диска: {disk_encryption()}",
              "- Модель не получает ни ключей, ни данных входа: коннекторы запускаются ядром отдельно от модели",
              "", "## Отзыв доступа",
              "`brief revoke <источник>`: источник отключается, файлы из его данных уходят из рабочей папки в архив "
              f"{B.STATE / 'отозвано'}, обязательства из него не используются, признаки людей из него стираются. "
              "Если компания убирает источник из разрешённых, то же происходит само при следующем запуске агента. "
              "Отзыв не возвращает то, что уже ушло наружу (задачи в системах задач, сообщения в бота), и не стирает "
              "таблицу меток.",
              "", "## Пределы политики",
              "- Политика ограничивает агентов и модель: что они читают, что делают сами, куда пишут. Она не защищает "
              "от самого сотрудника: программа стоит в его папке, и с правами на неё он может изменить код или удалить "
              "журнал. Системный файл политики сотрудник не подменит (он главнее переменной окружения и файла в ~/.brief), "
              "но гарантии от сотрудника дают только средства компании: управление парком, права на папку программы, "
              "мониторинг.",
              "- " + ("Политика системная, менять её может только администратор." if pol.managed else
                      "Политика НЕ системная (файл в папке пользователя или из переменной окружения): сотрудник может её "
                      "изменить. Для пилота допустимо, для работы нужен системный файл."),
              "- Программа и обновления: код берётся из репозитория без проверки подписи, помощники macOS подписаны "
              "без сертификата разработчика, библиотеки закреплены по версиям верхнего уровня."]
    return "\n".join(lines) + "\n"


def disk_encryption():
    """Зашифрован ли диск: без этого файлы с ключами читаются с вынутого диска."""
    import subprocess
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["fdesetup", "status"], capture_output=True, text=True, timeout=10).stdout
            return "FileVault включён" if "On" in out else "FileVault ВЫКЛЮЧЕН: включите в Настройках, раздел «Конфиденциальность и безопасность»"
        if os.name == "nt":
            out = subprocess.run(["powershell", "-NoProfile", "-Command",
                                  "(Get-BitLockerVolume -MountPoint $env:SystemDrive).ProtectionStatus"],
                                 capture_output=True, text=True, timeout=20).stdout
            if out.strip() in ("On", "1"):
                return "BitLocker включён"
            return "BitLocker не подтверждён (проверка требует прав администратора или он выключен)"
    except (OSError, subprocess.SubprocessError):
        pass
    return "не проверено"


def write_security(B, p):
    f = B.base_workspace(p) / "Отчёты" / "Для ИБ.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(security_text(B, p), encoding="utf-8")
    return f


# ---------------------------------------------------------------- пакет для поддержки

SECRET_KEYS = re.compile(r"(token|key|secret|pass|cookie|session|api|auth|hash)", re.I)


def scrub(v):
    if isinstance(v, dict):
        return {k: ("***" if SECRET_KEYS.search(k) else scrub(x)) for k, x in v.items()}
    if isinstance(v, list):
        return [scrub(x) for x in v]
    return v


def support(B, p, doctor_text, days=3):
    """Архив для поддержки: проверка, версия, настройки без ключей, политика, журнал действий (без содержимого)
    и служебные строки журналов агентов. Писем, сообщений, протоколов и досье в нём нет."""
    out = Path.home() / "Downloads" / f"Огонёк-поддержка-{datetime.now():%Y-%m-%d-%H%M}.zip"
    out.parent.mkdir(parents=True, exist_ok=True)
    ws = B.base_workspace(p)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for v in {p.get("name"), p.get("assistant_name")} - {None, ""}:
            doctor_text = doctor_text.replace(v, "***")  # имя владельца поддержке не нужно
        z.writestr("проверка.txt", doctor_text)
        news = B.ROOT / "ЧТО-НОВОГО.md"
        head = next((x for x in news.read_text(encoding="utf-8").splitlines() if x.startswith("## ")), "") if news.exists() else ""
        z.writestr("версия.txt", head + f"\n\n{sys.platform} python {sys.version.split()[0]}\n")
        prof = scrub(p)
        prof.pop("name", None)
        z.writestr("профиль.json", dumps(prof))
        pol = B.get_policy()
        z.writestr("политика.txt", pol.summary() + "\n\n" + dumps(pol.data))
        since = datetime.now() - timedelta(days=days)
        rows = []
        for r in audit_rows(B, since):  # строки, записанные до этой версии, могли хранить поисковые слова
            if isinstance(r.get("args"), list):
                r["args"] = [B.audit_arg(a) for a in r["args"]]
            if isinstance(r.get("path"), str):
                r["path"] = B.audit_path(r["path"])
            rows.append(r)
        z.writestr("журнал-действий.jsonl", "\n".join(json.dumps(r, ensure_ascii=False) for r in rows))
        logs = ws / "Журнал"
        if logs.exists():
            for f in sorted(logs.glob("*/*.log")):
                if f.stat().st_mtime < since.timestamp():
                    continue
                keep = [x for x in f.read_text(encoding="utf-8", errors="replace").splitlines()
                        if re.match(r"^\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\] (старт|готово|ошибка|пропуск|повтор|не получилось|уже идёт|пробный)", x)]
                z.writestr(f"журналы/{f.parent.name}-{f.name}", "\n".join(x[:300] for x in keep))
        for f in (logs / "launchd.log", B.STATE / "tick.log"):
            if f.exists():
                z.writestr(f"служебное/{f.name}", "\n".join(x[:300] for x in f.read_text(encoding="utf-8", errors="replace").splitlines()[-300:]))
    os.chmod(out, 0o600)
    return out
