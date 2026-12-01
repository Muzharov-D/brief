# -*- coding: utf-8 -*-
"""Реестр обязательств: кто кому что обещал, откуда это известно, к какому сроку и выполнено ли.

Лежит в рабочей папке: Обязательства/реестр.json, рядом читаемая копия Обязательства/Открытые.md.
Обязательство связано с источником (протокол созвона, письмо, чат), с людьми из справочника (people) и,
если есть, с задачей в системе задач. Статус проверяется по самой системе задач, а не по памяти модели.

  commitments add <файл.json>     {"items":[{"key","what","owner","to","due","source":{"kind","title","date","ref"},
                                  "task":{"system","list","title","id"}}]}; owner и to: "me", id из справочника,
                                  имя или адрес; повтор с тем же key обновляет запись
  commitments check               сверить открытые обязательства с задачами (Напоминания, Битрикс24)
  commitments for <кто> [...]     перед встречей: что мы обещали этим людям и что они нам, со статусами;
                                  кто: id из справочника, имя или адрес; --days N закрытые за N дней (30)
  commitments list [open|overdue|done|all]
  commitments close <id|key> [как выполнено]   владелец сказал, что сделано
  commitments drop <id|key> [почему]           больше не актуально
"""
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import people as P

FILE = "Обязательства/реестр.json"
VIEW = "Обязательства/Открытые.md"
KIND_TITLE = {"call": "созвон", "созвон": "созвон", "mail": "письмо", "письмо": "письмо", "tg": "Telegram",
              "telegram": "Telegram", "meeting": "встреча", "встреча": "встреча", "bot": "бот", "бот": "бот"}
ME_WORDS = {"me", "я", "мне", "мы", "нам"}
CHECK_FRESH = timedelta(minutes=10)


def now():
    return datetime.now().isoformat(timespec="minutes")


def parse_day(v):
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def ru_day(v):
    d = parse_day(v)
    return d.strftime("%d.%m") if d else ""


def norm_title(t):
    return re.sub(r"[^\w]+", " ", str(t or "").lower().replace("ё", "е")).strip()


class Registry:
    def __init__(self, ws, book):
        self.ws = Path(ws)
        self.book = book
        self.path = self.ws / FILE
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}
        self.data.setdefault("version", 1)
        self.items = self.data.setdefault("items", [])
        self.changed = False

    def save(self):
        if not self.changed:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = P.tmp_path(self.path)
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        tmp.replace(self.path)
        (self.ws / VIEW).write_text(self.view(), encoding="utf-8")
        self.changed = False

    def get(self, ref):
        return next((x for x in self.items if ref in (x["id"], x.get("key"))), None)

    def next_id(self):
        n = max([int(x["id"].split("-")[1]) for x in self.items if re.fullmatch(r"c-\d+", x["id"])] + [0]) + 1
        return f"c-{n:04d}"

    # ---------- люди ----------

    def who(self, v):
        """owner/to из агента: "me", id справочника, имя или адрес. Неясного не угадываем: оставляем текстом."""
        v = str(v or "").strip()
        if not v:
            return None, ""
        if v.lower() in ME_WORDS:
            return "me", self.book.get("me")["name"]
        if self.book.get(v):
            return v, self.book.get(v)["name"]
        obs = {"name": v, "email": v if "@" in v and not v.startswith("@") else "",
               "tg_username": v if v.startswith("@") else ""}
        r = self.book.resolve_one(obs, learn=True)
        if r.get("person") and not r.get("question"):
            return r["person"], r["person_name"]
        return None, P.clean_name(v) or v

    # ---------- запись ----------

    def add(self, items, via=None):
        """via: из каких источников (коннекторов) агент брал данные в этом запуске. По нему работает отзыв доступа."""
        res = []
        via = sorted(set(via or []))
        for it in items:
            what = str(it.get("what") or it.get("title") or "").strip()
            if not what:
                res.append({"error": "нет поля what"})
                continue
            key = str(it.get("key") or "").strip()
            old = self.get(key) if key else None
            owner, owner_name = self.who(it.get("owner") or "me")
            to, to_name = self.who(it.get("to"))
            src = it.get("source") if isinstance(it.get("source"), dict) else {"title": str(it.get("source") or "")}
            task = it.get("task") if isinstance(it.get("task"), dict) else {}
            fields = {"what": what[:300], "owner": owner, "owner_name": owner_name, "to": to, "to_name": to_name,
                      "due": str(it.get("due") or "")[:10] if parse_day(it.get("due")) else "",
                      "source": {k: str(src.get(k) or "")[:300] for k in ("kind", "title", "date", "ref") if src.get(k)},
                      "task": {k: str(task.get(k) or "")[:300] for k in ("system", "list", "title", "id") if task.get(k)}}
            if old:
                if old["status"] in ("done", "dropped"):
                    res.append({"id": old["id"], "skipped": "уже закрыто"})
                    continue
                for k, v in fields.items():
                    if v and old.get(k) != v:
                        old[k] = v
                        self.changed = True
                if via and not set(via) <= set(old.get("via") or []):
                    old["via"] = sorted(set(old.get("via") or []) | set(via))
                    self.changed = True
                res.append({"id": old["id"], "updated": True})
                continue
            row = {"id": self.next_id(), "key": key, **fields, "status": "open", "added": now(), "history": [[now(), "записано"]],
                   **({"via": via} if via else {})}
            self.items.append(row)
            self.changed = True
            out = {"id": row["id"], "added": True}
            if owner is None or (it.get("to") and to is None):
                out["уточнить"] = "человек не найден в справочнике однозначно: записал имя текстом"
            res.append(out)
        return res

    def set_status(self, ref, status, how):
        x = self.get(ref)
        if not x:
            return {"error": f"нет обязательства {ref}"}
        x["status"] = status
        x["done_at" if status == "done" else "dropped_at"] = now()
        x["how"] = how or ("владелец сказал, что сделано" if status == "done" else "владелец снял")
        x["history"].append([now(), x["how"]])
        self.changed = True
        return {"ok": True, "id": x["id"], "status": status}

    def revoke(self, connector_ids, kinds):
        """Доступ к источнику отозван: обязательства, найденные в нём, больше не используются (статус revoked).
        Запись не удаляется: в ней остаётся, когда и почему её сняли."""
        hit = []
        for x in self.items:
            if x["status"] == "revoked":
                continue
            if set(x.get("via") or []) & set(connector_ids) or (x.get("source") or {}).get("kind") in kinds:
                x["revoked_from"], x["status"] = x["status"], "revoked"
                x["history"].append([now(), "доступ к источнику отозван"])
                hit.append(x["id"])
        if hit:
            self.changed = True
        return hit

    # ---------- сверка с задачами ----------

    def check(self, fetch):
        """fetch() отдаёт задачи систем: [(система, задача, состояние)], состояние open, done или delegated.
        Совпадение по номеру задачи, по ключу, иначе по названию и списку."""
        tasks, note = fetch()
        if tasks is None:
            return {"note": note or "задачи не подключены: статусы не проверены"}
        by_id, by_key, by_title = {}, {}, {}
        for system, t, state in tasks:
            if t.get("id"):
                by_id[(system, str(t["id"]))] = (system, t, state)
            if t.get("key"):
                by_key[t["key"]] = (system, t, state)
            by_title.setdefault(norm_title(t.get("title")), []).append((system, t, state))
        changes = []
        for x in self.items:
            if x["status"] not in ("open", "check"):
                continue
            tk = x.get("task") or {}
            if not tk:
                continue
            hit = by_id.get((tk.get("system"), tk.get("id"))) if tk.get("id") else None
            hit = hit or (by_key.get(x["key"]) if x.get("key") else None)
            if not hit:
                same = by_title.get(norm_title(tk.get("title") or x["what"]), [])
                same = [h for h in same if not tk.get("list") or h[1].get("list") == tk["list"]] or same
                same = [h for h in same if not tk.get("system") or h[0] == tk["system"]] or same
                hit = sorted(same, key=lambda h: h[2] != "done")[0] if same else None  # закрытая важнее
            before = (x["status"], x.get("task_state"))
            if hit:
                system, t, state = hit
                x["task"].setdefault("system", system)
                if t.get("id"):
                    x["task"].setdefault("id", str(t["id"]))
                if state == "done":
                    x["status"], x["done_at"] = "done", t.get("completed") or now()[:10]
                    x["how"] = f"задача закрыта ({system}) {ru_day(x['done_at'])}"
                    x["history"].append([now(), x["how"]])
                else:
                    x["status"] = "open"
                    x["task_state"] = t.get("status") or ("в работе у исполнителя" if state == "delegated" else "открыта")
                    if t.get("responsible") and not x.get("owner"):
                        x["owner_name"] = t["responsible"]
                    if t.get("due") and t["due"] != x.get("due"):
                        x["due"] = t["due"]  # срок перенесли в самой задаче
            else:
                x["status"], x["task_state"] = "check", "задачи нет среди открытых и недавно закрытых"
            x["checked"] = now()
            if (x["status"], x.get("task_state")) != before:
                changes.append({"id": x["id"], "what": x["what"], "status": self.status_text(x)})
                self.changed = True
        self.data["checked"] = now()
        self.changed = True
        return {"checked": len([x for x in self.items if x["status"] in ("open", "check", "done")]), "изменилось": changes}

    # ---------- чтение ----------

    def reliability(self, today=None, days=180):
        """Кто выполняет обещания владельцу в срок: по каждому человеку за полгода.
        В срок: закрыто не позже срока. Не в срок: закрыто позже или срок прошёл, а не закрыто.
        Обещания без срока и снятые не считаются: по ним не скажешь, сдвинулось ли."""
        today = today or date.today()
        since = today - timedelta(days=days)
        out = {}
        for x in self.items:
            due = parse_day(x.get("due"))
            if x.get("owner") in (None, "", "me") or not due or x["status"] in ("dropped", "revoked") or due < since:
                continue
            r = out.setdefault(x["owner"], {"person": x["owner"], "name": x.get("owner_name") or x["owner"], "on_time": 0,
                                            "late": 0, "overdue": 0, "late_days": 0})
            if x["status"] == "done":
                done = parse_day(x.get("done_at")) or today
                if done <= due:
                    r["on_time"] += 1
                else:
                    r["late"] += 1
                    r["late_days"] += (done - due).days
            elif due < today:
                r["overdue"] += 1
                r["late_days"] += (today - due).days
        for r in out.values():
            r["total"] = r["on_time"] + r["late"] + r["overdue"]
            r["text"] = f"в срок {r['on_time']} из {r['total']}" + (f", сейчас просрочено {r['overdue']}" if r["overdue"] else "")
        return {k: v for k, v in out.items() if v["total"]}

    def status_text(self, x):
        if x["status"] == "done":
            return f"выполнено {ru_day(x.get('done_at'))}".strip() + (f" · {x['how']}" if x.get("how") else "")
        if x["status"] == "revoked":
            return "не используется: доступ к источнику отозван"
        if x["status"] == "dropped":
            return "снято" + (f": {x['how']}" if x.get("how") else "")
        if x["status"] == "check":
            return "проверить: " + (x.get("task_state") or "задача не найдена")
        d = parse_day(x.get("due"))
        if d and d < date.today():
            return f"просрочено на {(date.today() - d).days} дн. (срок {ru_day(x['due'])})"
        s = f"открыто, срок {ru_day(x['due'])}" if d else "открыто, срок не назван"
        if not x.get("task"):
            s += ", без задачи"
        elif x.get("task_state") and x["task_state"] not in ("открыта",):
            s += f", {x['task_state']}"
        return s

    def source_text(self, x):
        s = x.get("source") or {}
        kind = KIND_TITLE.get(str(s.get("kind", "")).lower(), s.get("kind", ""))
        bits = [b for b in (kind, f"«{s['title']}»" if s.get("title") else "", ru_day(s.get("date"))) if b]
        return " ".join(bits)

    def row(self, x):
        out = {"id": x["id"], "what": x["what"], "кто": x.get("owner_name") or "не указан",
               "кому": x.get("to_name") or "", "статус": self.status_text(x), "источник": self.source_text(x)}
        if (x.get("source") or {}).get("ref"):
            out["ссылка"] = x["source"]["ref"]
        if x["status"] == "open" and parse_day(x.get("due")) and parse_day(x["due"]) < date.today():
            out["overdue_days"] = (date.today() - parse_day(x["due"])).days
        return out

    def for_people(self, pids, days=30):
        since = (date.today() - timedelta(days=days)).isoformat()
        we, they = [], []
        for x in self.items:
            if x["status"] in ("dropped", "revoked"):
                continue
            if x["status"] == "done" and str(x.get("done_at", ""))[:10] < since:
                continue
            if x.get("owner") == "me" and x.get("to") in pids:
                we.append(x)
            elif x.get("owner") in pids:
                they.append(x)
        key = lambda x: ({"check": 0, "open": 1, "done": 2}.get(x["status"], 3), x.get("due") or "9999")
        return [self.row(x) for x in sorted(we, key=key)], [self.row(x) for x in sorted(they, key=key)]

    def view(self):
        """Читаемая копия для человека: открытые и требующие проверки, по людям."""
        rows = [x for x in self.items if x["status"] in ("open", "check")]
        lines = [f"# Открытые обязательства", f"Обновлено: {now().replace('T', ' ')}. Источник: реестр.json, "
                 f"правится через Огонька.", ""]
        groups = (("Я должен", lambda x: x.get("owner") == "me"), ("Мне должны", lambda x: x.get("owner") != "me"))
        for title, cond in groups:
            part = sorted([x for x in rows if cond(x)], key=lambda x: x.get("due") or "9999")
            if not part:
                continue
            lines.append(f"## {title}")
            for x in part:
                who = x.get("to_name") if x.get("owner") == "me" else x.get("owner_name")
                lines.append(f"- {x['what']} · {who or 'без имени'} · {self.status_text(x)} · {self.source_text(x)} ({x['id']})")
            lines.append("")
        if not rows:
            lines.append("Открытых обязательств нет.")
        return "\n".join(lines) + "\n"


def tasks_fetch(run_tasks):
    """Задачи из подключённых систем в общий вид. run_tasks(args) отдаёт (код, текст) команды tasks."""
    def systems(out):
        try:
            data = json.loads(out)
        except ValueError:
            return None
        if not isinstance(data, dict) or "error" in data:
            return None
        if "как_устроено" in data:  # несколько систем: ответы по ключам систем
            return {k: v for k, v in data.items() if k != "как_устроено" and isinstance(v, dict)}
        return {"": data}

    def go():
        code, out = run_tasks(["list", "3650"])
        open_ = systems(out) if code == 0 else None
        if open_ is None:
            return None, "задачи не подключены или не ответили: статусы не проверены"
        code, out = run_tasks(["done", "60"])
        done = (systems(out) if code == 0 else None) or {}
        res = []
        for sysname, d in open_.items():
            for t in (d.get("due") or []) + (d.get("agent_lists_undated") or []):
                res.append((sysname, t, "open"))
            for t in d.get("delegated") or []:
                res.append((sysname, t, "delegated"))
        for sysname, d in done.items():
            for t in d.get("completed") or []:
                res.append((sysname, t, "done"))
        return res, ""
    return go


def command(args, ws, owner_name, run_tasks, via=None):
    sub, rest = (args[0] if args else "list"), list(args[1:])
    book = P.Book(ws, owner_name)
    reg = Registry(ws, book)
    fetch = tasks_fetch(run_tasks)
    try:
        if sub == "add":
            if not rest:
                return 1, P.dumps({"error": "commitments add <файл.json>"})
            out = {"items": reg.add(P.read_items(rest[0], ws).get("items", []), via)}
        elif sub == "check":
            out = reg.check(fetch)
        elif sub == "for":
            days = 30
            if "--days" in rest:
                i = rest.index("--days")
                days = int(rest[i + 1]) if i + 1 < len(rest) and rest[i + 1].isdigit() else 30
                del rest[i:i + 2]
            fresh = reg.data.get("checked") and datetime.now() - datetime.fromisoformat(reg.data["checked"]) < CHECK_FRESH
            checked = {} if fresh else reg.check(fetch)
            pids, unclear, found = [], [], []
            for q in rest:
                hits = book.find(q)
                strong = [p for m, p in hits if m in ("точно", "full")]
                if len(strong) == 1 or len(hits) == 1:
                    p = (strong or [hits[0][1]])[0]
                    pids.append(p["id"])
                    found.append({"запрос": q, "person": p["id"], "name": p["name"]})
                elif hits:
                    unclear.append({"запрос": q, "похожие": [book.describe(p) for _, p in hits]})
                else:
                    unclear.append({"запрос": q, "похожие": [], "note": "в справочнике нет"})
            we, they = reg.for_people(set(pids), days)
            out = {"люди": found, "мы_обещали": we, "нам_обещали": they}
            if unclear:
                out["уточнить"] = unclear
            if checked.get("note"):
                out["note"] = checked["note"]
        elif sub == "list":
            which = rest[0] if rest else "open"
            pick = {"open": lambda x: x["status"] in ("open", "check"), "done": lambda x: x["status"] == "done",
                    "overdue": lambda x: x["status"] == "open" and parse_day(x.get("due")) and parse_day(x["due"]) < date.today(),
                    "all": lambda x: True}.get(which)
            if not pick:
                return 1, P.dumps({"error": "commitments list [open|overdue|done|all]"})
            rows = [reg.row(x) for x in reg.items if pick(x)]
            out = {"мы_обещали": [r for r, x in zip(rows, [x for x in reg.items if pick(x)]) if x.get("owner") == "me"],
                   "нам_обещали": [r for r, x in zip(rows, [x for x in reg.items if pick(x)]) if x.get("owner") != "me"],
                   "проверено": reg.data.get("checked", "")}
        elif sub in ("close", "drop"):
            if not rest:
                return 1, P.dumps({"error": f"commitments {sub} <id|key> [текст]"})
            out = reg.set_status(rest[0], "done" if sub == "close" else "dropped", " ".join(rest[1:]))
        else:
            return 1, P.dumps({"error": f"commitments: нет команды «{sub}»"})
    except (OSError, ValueError) as e:
        return 1, P.dumps({"error": f"commitments {sub}: {e}"})
    reg.save()
    book.save()
    return (1 if isinstance(out, dict) and "error" in out else 0), P.dumps(out)
