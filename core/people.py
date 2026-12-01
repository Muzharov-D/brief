# -*- coding: utf-8 -*-
"""Справочник людей: один человек в почте, календаре, Telegram, Битрикс24 и записях созвонов.

Лежит в рабочей папке: Люди/справочник.json (рядом с досье «Имя Фамилия.md»). Человек узнаётся по точным
признакам (адрес почты, Telegram, номер в Битрикс24) или по имени. Если по имени подходят несколько человек
или точный признак спорит с уже известным, справочник ничего не склеивает сам: он заводит вопрос владельцу.

  people resolve <файл.json>    кто это: {"items":[{"name","email","tg_id","tg_username","bitrix_id","source"}],
                                "learn": true}; learn заводит новых людей и привязывает новые признаки
  people find <запрос>          поиск по имени, адресу, @username или номеру в Битрикс24 (только чтение)
  people show <id>              всё, что известно о человеке
  people list                   все люди справочника
  people questions              открытые вопросы владельцу: «это один человек?»
  people answer <N> <да|нет|номер>  ответ владельца на вопрос N
  people link <файл.json>       {"items":[{"person":"<id>"|"new", "name","email","tg_username","tg_id","bitrix_id",
                                "alias","role","org"}]}: добавить признаки человеку (по слову владельца)
  people merge <id> <id2>       второго влить в первого (одного человека завели дважды)
  people agenda [<кто> …]       к разговору: что владелец хочет обсудить с человеком при встрече
  people agenda add <кто> <текст>   добавить пункт («для Орлова: обсудить нагрузку»)
  people agenda done <кто> <номер|all>  обсудили: пункт уходит из списка
"""
import json
import os
import re
import threading
from datetime import datetime
from pathlib import Path

FILE = "Люди/справочник.json"
IDS = ("email", "tg_id", "tg_username", "bitrix_id")
ID_FIELD = {"email": "emails", "tg_id": "tg_ids", "tg_username": "tg_usernames", "bitrix_id": "bitrix_ids"}
ID_TITLE = {"email": "почта", "tg_id": "Telegram", "tg_username": "Telegram", "bitrix_id": "Битрикс24"}
SOURCE_TITLE = {"mail": "письмо", "tg": "Telegram", "calendar": "календарь", "bitrix": "Битрикс24", "call": "созвон",
                "bot": "бот", "dossier": "досье"}

LAT = dict(zip("абвгдеёзийклмнопрстуфыэ", "abvgdeeziiklmnoprstufie"))
LAT.update({"ж": "zh", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ь": "", "ю": "yu", "я": "ya"})


def today():
    return datetime.now().strftime("%Y-%m-%d")


def now():
    return datetime.now().isoformat(timespec="minutes")


# ---------- имена ----------

def tmp_path(path):
    """Свой временный файл у каждого процесса и потока: агенты стартуют одновременно и пишут одни и те же файлы,
    с общим «файл.tmp» один переименовывал чужую запись, а второй падал (FileNotFoundError)."""
    return path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")


# Короткие имена: владелец в профиле «Илюша», в протоколах «Задачи Ильи»; в списке важных «Паша», в почте «Павел».
FULL_FIRST = {"дима": "дмитрий", "саша": "александр", "слава": "вячеслав", "лена": "елена", "женя": "евгений",
              "миша": "михаил", "сережа": "сергей", "серёжа": "сергей", "коля": "николай", "паша": "павел", "ваня": "иван",
              "леша": "алексей", "лёша": "алексей", "катя": "екатерина", "настя": "анастасия", "таня": "татьяна",
              "оля": "ольга", "юля": "юлия", "наташа": "наталья", "маша": "мария", "аня": "анна", "ира": "ирина",
              "костя": "константин", "витя": "виктор", "толя": "анатолий", "гоша": "георгий", "петя": "пётр",
              "вова": "владимир", "володя": "владимир", "гриша": "григорий", "рома": "роман", "андрюша": "андрей",
              "света": "светлана", "галя": "галина", "надя": "надежда", "лиза": "елизавета", "даша": "дарья",
              "игорёк": "игорь", "илюша": "илья", "стас": "станислав", "влад": "владислав", "макс": "максим", "тёма": "артём"}


def first_forms(name):
    """Имя и его полная форма: «Саша» даёт «саша» и «александр»."""
    w = (name or "").split()[:1]
    if not w:
        return set()
    f = w[0].lower()
    return {f, FULL_FIRST.get(f, f)}


def skeleton(word):
    """Слово к общему виду для сравнения: кириллица и латиница сводятся к одной записи (Anna = Анна, Dmitriy = Дмитрий)."""
    w = word.lower().replace("ё", "е")
    w = "".join(LAT.get(ch, ch) for ch in w)
    for a, b in (("iya", "ia"), ("kh", "h"), ("x", "ks"), ("w", "v"), ("ph", "f"), ("ck", "k"), ("iy", "i"),
                 ("yi", "i"), ("ij", "i"), ("y", "i"), ("j", "i"), ("ie", "e"), ("ii", "i")):  # Евгений = Evgeniy
        w = w.replace(a, b)
    return re.sub(r"[^a-z0-9]", "", w)


def close(a, b):
    """Два слова имени совпадают: одинаковый общий вид или одна опечатка у длинного слова (Aleksandr и Alexander)."""
    if a == b:
        return True
    if min(len(a), len(b)) < 6 or abs(len(a) - len(b)) > 1:
        return False
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] <= 1


def clean_name(name):
    """«Anna Smirnova (принял)», «"Анна" <a@x.ru>», «@anna» к имени без служебного."""
    s = re.sub(r"<[^>]*>|\([^)]*\)|\"|«|»", " ", str(name or ""))
    s = re.sub(r"\S+@\S+", " ", s)
    return re.sub(r"\s+", " ", s).strip(" ,;:")


def tokens(name):
    """Слова имени: полные и инициалы («А.» или одиночная буква) отдельно."""
    full, initials = [], []
    for t in re.findall(r"[^\W\d_]+\.?", clean_name(name)):
        core = t.rstrip(".")
        if len(core) == 1 or (t.endswith(".") and len(core) <= 2):
            initials.append(skeleton(core)[:1])
        elif len(core) > 1:
            full.append(skeleton(core))
    return full, initials


def name_match(obs, names):
    """Насколько имя из источника похоже на одно из имён человека: full, partial, single или None."""
    of, oi = tokens(obs)
    if not of:
        return None
    best = None
    for n in names:
        pf, _ = tokens(n)
        if not pf:
            continue
        used, hit = set(), 0
        for t in of:
            j = next((k for k, x in enumerate(pf) if k not in used and close(t, x)), None)
            if j is not None:
                used.add(j)
                hit += 1
        if hit == len(of) and len(of) >= 2:
            if not oi or all(any(x.startswith(i) for k, x in enumerate(pf) if k not in used) for i in oi):
                return "full"
            best = "partial"
        elif hit == len(of) == 1 and oi:
            if all(any(x.startswith(i) for k, x in enumerate(pf) if k not in used) for i in oi):
                best = best or "partial"
        elif hit == len(of) == 1:
            best = best or "single"
        elif hit >= 1 and len(of) >= 2 and len(pf) >= 2 and hit == len(pf):
            best = best or "partial"  # «Анна Сергеевна Смирнова» в источнике, в справочнике «Анна Смирнова»
    return best


# ---------- признаки ----------

def norm_id(kind, v):
    v = str(v or "").strip()
    if not v:
        return ""
    if kind == "email":
        m = re.search(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", v)
        return m.group(0).lower() if m else ""
    if kind == "tg_username":
        v = v.lstrip("@").lower()
        return v if re.fullmatch(r"[a-z0-9_]{3,64}", v) else ""
    if kind in ("tg_id", "bitrix_id"):
        return v if re.fullmatch(r"-?\d+", v) else ""
    return v


def obs_ids(obs):
    """Точные признаки из наблюдения. Адрес из имени «Анна <a@x.ru>» тоже берём."""
    out = {}
    for k in IDS:
        v = norm_id(k, obs.get(k))
        if not v and k == "email":
            v = norm_id(k, obs.get("name"))
        if v:
            out[k] = v
    return out


def sig(kind, v):
    return f"{kind}:{v}"


def slug(name, taken):
    base = "-".join(skeleton(t) for t in re.findall(r"[^\W\d_]+", clean_name(name))[:3]) or "chelovek"
    s, i = base, 2
    while s in taken:
        s, i = f"{base}-{i}", i + 1
    return s


# ---------- хранилище ----------

class Book:
    def __init__(self, ws, owner_name=""):
        self.ws = Path(ws)
        self.path = self.ws / FILE
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}
        self.data.setdefault("version", 1)
        self.people = self.data.setdefault("people", [])
        self.questions = self.data.setdefault("questions", [])
        self.changed = False
        me = self.get("me")
        if not me:
            self.people.insert(0, self.blank("me", owner_name or "Владелец"))
            self.changed = True
        elif owner_name and me["name"] in ("", "Владелец"):
            me["name"] = owner_name
            self.changed = True
        self.import_dossiers()

    @staticmethod
    def blank(pid, name):
        return {"id": pid, "name": name, "role": "", "org": "", "aliases": [], "emails": [], "tg_ids": [],
                "tg_usernames": [], "bitrix_ids": [], "not_same": [], "file": "", "added": today(), "updated": today()}

    def save(self):
        if not self.changed:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = tmp_path(self.path)
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        tmp.replace(self.path)
        self.changed = False

    def get(self, pid):
        return next((x for x in self.people if x["id"] == pid), None)

    def revoke(self, fields, sources):
        """Доступ к источнику отозван: убрать признаки, полученные из него (номера Telegram, Битрикс24),
        и открытые вопросы, заданные по его данным. Сами люди остаются: имя и роль владелец знает и без источника."""
        n = 0
        for x in self.people:
            for f in fields:
                if x.get(f):
                    n += len(x[f])
                    x[f] = []
        before = len(self.questions)
        self.questions[:] = [q for q in self.questions if q.get("status") != "open" or (q.get("obs") or {}).get("source") not in sources]
        if n or len(self.questions) != before:
            self.changed = True
        return n

    def names(self, person):
        return [person["name"], *person.get("aliases", [])]

    def new_person(self, name):
        p = self.blank(slug(name, {x["id"] for x in self.people}), clean_name(name) or name)
        self.people.append(p)
        self.changed = True
        return p

    def add_alias(self, person, name):
        name = clean_name(name)
        if not name or "@" in name or name_match(name, self.names(person)) in ("full", "single"):
            return
        if len(tokens(name)[0]) >= 1 and name not in person["aliases"]:
            person["aliases"].append(name)
            person["updated"] = today()
            self.changed = True

    def add_id(self, person, kind, v):
        field = ID_FIELD[kind]
        if v and v not in person[field]:
            person[field].append(v)
            person["updated"] = today()
            self.changed = True

    def import_dossiers(self):
        """Досье «Люди/Имя Фамилия.md», которые пишут агенты и сам владелец, попадают в справочник сами:
        имя из названия файла, роль из строки «Компания и роль», адреса и @username из текста."""
        d = self.ws / "Люди"
        if not d.is_dir():
            return
        known = {x.get("file") for x in self.people}
        for f in sorted(d.glob("*.md")):
            rel = f"Люди/{f.name}"
            if f.name.startswith("_") or rel in known:
                continue
            try:
                text = f.read_text(encoding="utf-8", errors="replace")[:20000]
            except OSError:
                continue
            match = [x for x in self.people if x["id"] != "me" and not x.get("file") and name_match(f.stem, self.names(x)) == "full"]
            p = match[0] if len(match) == 1 else self.new_person(f.stem)
            p["file"] = rel
            role = re.search(r"^Компания и роль:\s*(.+)$", text, re.M)
            if role and not p["role"]:
                p["role"] = role.group(1).strip()[:200]
            contacts = "\n".join(re.findall(r"^(?:Контакты|Почта|Telegram|Email|E-mail):.*$", text, re.M | re.I))
            for e in re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", contacts):
                self.add_id(p, "email", e.lower())
            for u in re.findall(r"(?<![\w.])@([A-Za-z0-9_]{4,64})\b", contacts):
                self.add_id(p, "tg_username", u.lower())
            self.changed = True

    # ---------- кто это ----------

    def by_ids(self, ids):
        hits = {}
        for k, v in ids.items():
            for p in self.people:
                if v in p[ID_FIELD[k]]:
                    hits.setdefault(p["id"], []).append(k)
        return hits

    def candidates(self, name, ids):
        out = []
        if not clean_name(name):
            return out
        signs = {sig(k, v) for k, v in ids.items()}
        for p in self.people:
            if signs & set(p.get("not_same", [])):
                continue
            m = name_match(name, self.names(p))
            if m:
                out.append((m, p))
        return out

    def describe(self, p):
        bits = [x for x in (p.get("role"), p.get("org")) if x]
        bits += p["emails"][:1] + ["@" + u for u in p["tg_usernames"][:1]]
        return p["name"] + (f" ({', '.join(bits)})" if bits else "")

    def obs_text(self, obs, ids):
        name = clean_name(obs.get("name")) or "без имени"
        bits = [("@" + v if k == "tg_username" else (f"Битрикс24 №{v}" if k == "bitrix_id" else
                 (f"Telegram id {v}" if k == "tg_id" else v))) for k, v in ids.items()]
        src = SOURCE_TITLE.get(obs.get("source", ""), obs.get("source", ""))
        if src:
            bits.append(src)
        return f"«{name}»" + (f" ({', '.join(bits)})" if bits else "")

    def ask(self, obs, ids, cands, kind):
        cand_ids = [p["id"] for p in cands]
        key = "|".join(sorted(sig(k, v) for k, v in ids.items()) or [skeleton(clean_name(obs.get("name")))]) + \
            "#" + ",".join(sorted(cand_ids))
        old = next((q for q in self.questions if q["key"] == key and q["status"] == "open"), None)
        if old:
            return old
        n = max([q["n"] for q in self.questions] + [0]) + 1
        who = self.obs_text(obs, ids)
        if len(cands) == 1:
            text = f"Это один человек? {who} и {self.describe(cands[0])}. Ответ: «люди {n} да» или «люди {n} нет»."
        else:
            opts = " ".join(f"{i}) {self.describe(p)}" for i, p in enumerate(cands, 1))
            text = f"Кто это: {who}? {opts}. Ответ: «люди {n} <номер>» или «люди {n} нет», если никто из них."
        q = {"n": n, "key": key, "kind": kind, "obs": {k: v for k, v in obs.items() if k != "learn"},
             "candidates": cand_ids, "text": text, "status": "open", "created": today()}
        self.questions.append(q)
        self.changed = True
        return q

    def resolve_one(self, obs, learn):
        """Одно наблюдение: кто это. Склеиваем только то, в чём уверены; спорное становится вопросом владельцу."""
        ids = obs_ids(obs)
        name = obs.get("name") or ""
        res = {"name": clean_name(name), "source": obs.get("source", "")}
        hits = self.by_ids(ids)
        if len(hits) > 1:
            res.update(match="неясно", candidates=[self.describe(self.get(x)) for x in hits])
            if learn:
                res["question"] = self.ask(obs, ids, [self.get(x) for x in hits], "conflict")["n"]
            return res
        if len(hits) == 1:
            p = self.get(next(iter(hits)))
            if learn:
                for k, v in ids.items():
                    self.add_id(p, k, v)
                if name and name_match(name, self.names(p)) in ("partial", "single"):
                    self.add_alias(p, name)  # «Аня», «Смирнова А.»: так её зовут в этом источнике
            return {**res, "person": p["id"], "person_name": p["name"], "match": "точно"}
        cands = self.candidates(name, ids)
        full = [p for m, p in cands if m == "full"]
        if len(full) == 1:
            p = full[0]
            res.update(person=p["id"], person_name=p["name"], match="по имени")
            if learn:
                clash = [k for k in ids if p[ID_FIELD[k]] and k != "email"]
                if clash or (ids.get("email") and p["emails"]):
                    res["question"] = self.ask(obs, ids, [p], "same")["n"]  # уже есть другой признак того же вида
                else:
                    for k, v in ids.items():
                        self.add_id(p, k, v)
                    self.add_alias(p, name)
            return res
        many = full if len(full) > 1 else [p for m, p in cands]
        if many:
            res.update(match="неясно", candidates=[self.describe(p) for p in many])
            if learn and (ids or len(tokens(name)[0]) >= 2):
                res["question"] = self.ask(obs, ids, many, "which")["n"]
            return res
        if learn and (ids or len(tokens(name)[0]) >= 2):
            p = self.new_person(name or next(iter(ids.values())))
            for k, v in ids.items():
                self.add_id(p, k, v)
            return {**res, "person": p["id"], "person_name": p["name"], "match": "новый"}
        return {**res, "match": "нет"}

    def find(self, query):
        """Поиск для агента и владельца: по признаку точно, по имени с похожими."""
        q = str(query or "").strip()
        if not q:
            return []
        if q in ("я", "me") or self.get(q):
            return [("точно", self.get("me" if q in ("я", "me") else q))]
        ids = {}
        for k in ("email", "tg_username", "bitrix_id"):
            v = norm_id(k, q)
            if v and (k != "tg_username" or q.startswith("@")):
                ids[k] = v
        if re.fullmatch(r"-?\d+", q):
            ids["tg_id"] = q
        hits = self.by_ids(ids)
        if hits:
            return [("точно", self.get(x)) for x in hits]
        order = {"full": 0, "partial": 1, "single": 2}
        return [(m, p) for m, p in sorted(self.candidates(q, {}), key=lambda x: order[x[0]])]

    def card(self, p):
        return {k: v for k, v in p.items() if v not in ("", [], None)}

    def answer(self, n, word):
        q = next((x for x in self.questions if x["n"] == n), None)
        if not q:
            return {"error": f"вопроса {n} нет"}
        if q["status"] != "open":
            return {"error": f"на вопрос {n} уже ответили", "answer": q.get("answer")}
        obs, ids = q["obs"], obs_ids(q["obs"])
        cands = [self.get(x) for x in q["candidates"] if self.get(x)]
        w = str(word).strip().lower()
        pick = None
        if w in ("да", "yes", "+", "ок", "ok") and len(cands) == 1:
            pick = cands[0]
        elif w.isdigit() and 1 <= int(w) <= len(cands):
            pick = cands[int(w) - 1]
        elif w not in ("нет", "no", "-", "никто"):
            return {"error": "ответ: «да», «нет» или номер варианта"}
        if pick:
            if q["kind"] == "conflict":  # точные признаки нашлись у разных людей: значит, это один человек
                for other in cands:
                    if other is not pick:
                        self.merge(pick["id"], other["id"])
            for k, v in ids.items():
                self.add_id(pick, k, v)
            if obs.get("name"):
                self.add_alias(pick, obs["name"])
            result = {"ok": True, "person": pick["id"], "person_name": pick["name"]}
        else:
            for p in cands:
                for k, v in ids.items():
                    if sig(k, v) not in p["not_same"]:
                        p["not_same"].append(sig(k, v))
            p = None
            if q["kind"] != "conflict" and (ids or len(tokens(obs.get("name", ""))[0]) >= 2):
                p = self.new_person(obs.get("name") or next(iter(ids.values())))
                for k, v in ids.items():
                    self.add_id(p, k, v)
                for c in cands:
                    c["not_same"].append(f"person:{p['id']}")
                    p["not_same"].append(f"person:{c['id']}")
            result = {"ok": True, "person": p["id"] if p else None, "person_name": p["name"] if p else None,
                      "note": "записал как отдельного человека" if p else "запомнил, что это разные люди"}
        q["status"], q["answer"], q["answered"] = "answered", w, today()
        self.changed = True
        return result

    def merge(self, keep_id, drop_id):
        keep, drop = self.get(keep_id), self.get(drop_id)
        if not keep or not drop or keep is drop or drop_id == "me":
            return {"error": "кого с кем склеить: нужны два разных id, «me» вливается только как первый"}
        for f in ID_FIELD.values():
            for v in drop[f]:
                if v not in keep[f]:
                    keep[f].append(v)
        self.add_alias(keep, drop["name"])
        for a in drop["aliases"]:
            self.add_alias(keep, a)
        for k in ("role", "org", "file"):
            keep[k] = keep[k] or drop[k]
        keep["not_same"] = [x for x in keep["not_same"] + drop["not_same"] if x not in (f"person:{keep_id}", f"person:{drop_id}")]
        for a in drop.get("agenda") or []:  # к разговору: пункты второго не теряются
            self.agenda_add(keep, a["text"], a.get("source", ""), a.get("at"))
        self.people.remove(drop)
        keep.setdefault("merged", []).append(drop_id)
        self.changed = True
        return {"ok": True, "person": keep_id, "merged": drop_id}

    # ---------- к разговору ----------

    def who(self, q):
        """Человек по id или имени: (человек, None) или (None, ошибка с похожими)."""
        p = self.get(q)
        if p:
            return p, None
        hits = self.find(q)
        strong = [x for m, x in hits if m in ("точно", "full")]
        if len(strong) == 1 or len(hits) == 1:
            return (strong or [hits[0][1]])[0], None
        if hits:
            return None, {"error": f"«{q}»: подходят несколько, уточните", "похожие": [self.describe(x) for _, x in hits]}
        return None, {"error": f"«{q}»: в справочнике нет"}

    def agenda_add(self, p, text, source="", at=None):
        text = re.sub(r"\s+", " ", str(text or "")).strip()
        items = p.setdefault("agenda", [])
        if not text:
            return None
        same = next((a for a in items if a["text"].lower() == text.lower()), None)
        if same:
            return same
        a = {"n": max([x["n"] for x in items] + [0]) + 1, "text": text, "at": at or now(), **({"source": source} if source else {})}
        items.append(a)
        p["updated"] = today()
        self.changed = True
        return a

    def agenda_done(self, p, which):
        items = p.get("agenda") or []
        gone = items[:] if str(which) == "all" else [a for a in items if str(a["n"]) == str(which)]
        if not gone:
            return []
        p["agenda"] = [a for a in items if a not in gone]
        p.setdefault("agenda_done", []).extend({**a, "done": now()} for a in gone)
        p["agenda_done"] = p["agenda_done"][-20:]
        self.changed = True
        return gone

    def agenda_list(self, people=None):
        rows = people if people is not None else [p for p in self.people if p.get("agenda")]
        return [{"person": p["id"], "name": p["name"], "к_разговору": p.get("agenda") or []} for p in rows]

    def link(self, items):
        done = []
        for it in items:
            pid = it.get("person")
            p = self.new_person(it.get("name") or "Без имени") if pid == "new" else self.get(pid)
            if not p:
                done.append({"error": f"нет человека {pid}"})
                continue
            for k, v in obs_ids(it).items():
                self.add_id(p, k, v)
            for k in ("role", "org"):
                if it.get(k):
                    p[k] = str(it[k])[:200]
                    self.changed = True
            for a in [it.get("alias")] + ([it.get("name")] if pid != "new" else []):
                if a:
                    self.add_alias(p, a)
            p["updated"] = today()
            done.append({"ok": True, "person": p["id"], "person_name": p["name"]})
        return done

    def open_questions(self):
        return [{"n": q["n"], "text": q["text"]} for q in self.questions if q["status"] == "open"]


def label(book, pid, fallback=""):
    p = book.get(pid) if pid else None
    return p["name"] if p else fallback


def read_items(arg, ws):
    f = Path(arg).expanduser()
    f = f if f.is_absolute() else Path(ws) / f
    data = json.loads(f.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {"items": data}


def command(args, ws, owner_name=""):
    """Вход из brief run people …; возвращает (код, JSON-текст)."""
    sub, rest = (args[0] if args else "list"), list(args[1:])
    book = Book(ws, owner_name)
    try:
        if sub == "resolve":
            if not rest:
                return 1, dumps({"error": "people resolve <файл.json>"})
            data = read_items(rest[0], ws)
            learn = bool(data.get("learn", True))
            res = [book.resolve_one(o if isinstance(o, dict) else {"name": str(o)}, learn) for o in data.get("items", [])]
            out = {"items": res}
            asks = [q for q in book.open_questions() if any(r.get("question") == q["n"] for r in res)]
            if asks:
                out["спросить_владельца"] = asks
                out["как"] = ("Эти вопросы добавь в конец сообщения владельцу как есть. Ничего не склеивай сам: "
                              "ответ придёт в бота, его разберёт команда people answer.")
        elif sub == "find":
            hits = book.find(" ".join(rest))
            out = {"items": [{"match": {"full": "по имени", "partial": "похоже", "single": "одно слово совпало"}.get(m, m),
                              **book.card(p)} for m, p in hits]}
            if len(hits) > 1:
                out["note"] = "несколько похожих: если неясно, о ком речь, спроси владельца"
        elif sub == "show":
            p = book.get(rest[0]) if rest else None
            out = book.card(p) if p else {"error": "нет такого человека; поиск: people find <имя>"}
        elif sub == "list":
            out = {"people": [{"id": p["id"], "name": p["name"], "role": p.get("role", ""),
                               "признаки": sum(len(p[f]) for f in ID_FIELD.values())} for p in book.people],
                   "вопросов": len(book.open_questions())}
        elif sub == "questions":
            out = {"items": book.open_questions()}
        elif sub == "answer":
            if len(rest) < 2 or not rest[0].isdigit():
                return 1, dumps({"error": "people answer <номер вопроса> <да|нет|номер варианта>"})
            out = book.answer(int(rest[0]), rest[1])
        elif sub == "link":
            if not rest:
                return 1, dumps({"error": "people link <файл.json>"})
            out = {"items": book.link(read_items(rest[0], ws).get("items", []))}
        elif sub == "agenda":
            act = rest[0] if rest and rest[0] in ("add", "done", "list") else "list"
            args = rest[1:] if rest and rest[0] in ("add", "done", "list") else rest
            if act == "add":
                if len(args) < 2:
                    return 1, dumps({"error": "people agenda add <кто> <текст>"})
                p, err = book.who(args[0])
                if err:
                    return 1, dumps(err)
                src = os.environ.get("BRIEF_ACTOR") or os.environ.get("BRIEF_AGENT") or ""
                out = {"person": p["id"], "name": p["name"], "added": book.agenda_add(p, " ".join(args[1:]), src),
                       "к_разговору": p["agenda"]}
            elif act == "done":
                if len(args) < 2:
                    return 1, dumps({"error": "people agenda done <кто> <номер|all>"})
                p, err = book.who(args[0])
                if err:
                    return 1, dumps(err)
                out = {"person": p["id"], "done": book.agenda_done(p, args[1]), "к_разговору": p.get("agenda") or []}
            else:
                found, errs = [], []
                for q in args:
                    p, err = book.who(q)
                    (found.append(p) if p else errs.append(err))
                out = {"items": book.agenda_list(found if args else None)}
                if errs:
                    out["уточнить"] = errs
        elif sub == "merge":
            if len(rest) < 2:
                return 1, dumps({"error": "people merge <id> <id2>"})
            out = book.merge(rest[0], rest[1])
        else:
            return 1, dumps({"error": f"people: нет команды «{sub}»", "usage": __doc__.split("\n\n", 2)[-1]})
    except (OSError, ValueError) as e:
        return 1, dumps({"error": f"people {sub}: {e}"})
    book.save()
    return (1 if isinstance(out, dict) and "error" in out else 0), dumps(out)


def dumps(x):
    return json.dumps(x, ensure_ascii=False, indent=1)
