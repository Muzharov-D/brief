# -*- coding: utf-8 -*-
"""brief: личный ассистент, который работает на этом компьютере.

Команды (все печатают понятный текст или JSON):
  brief setup                           мастер настройки в браузере (по шагам или экран «Доступы»)
  brief run <возможность> <аргументы>   вызвать коннектор: mail, draft, calendar, tasks, tg, voice, calls
                                        и встроенные: people (справочник людей), commitments (реестр обязательств),
                                        approvals list|confirm N|reject N (действия, ждущие согласия владельца)
  brief agent <агент> [force] [dry]     запустить агента сейчас (force: даже если нового нет;
                                        dry: пробно, ничего не отправляет и не меняет, отчёт в ~/.brief/state/dry)
  brief agents                          какие агенты есть, когда работают, включены ли
  brief connectors                      что можно подключить и что каждый коннектор может и не может
  brief profile [ключ [значение]]       настройки (имя, род, папка, модель); без аргументов показать
  brief audit [дней=1]                  журнал: что агенты читали и что сделали
  brief doctor                          проверка: что работает, что нет и что сделать
  brief schedule install|remove|list    расписание агентов в macOS
  brief update                          обновить ядро и агентов, свои настройки не трогает
  brief access                          Mac: вызвать запросы macOS на доступ для работы в фоне (нажать «Разрешить»)
  brief alert [текст]                   показать уведомление на компьютере (так Огонёк сообщает, если Telegram недоступен)
  brief app setup|sync|install|status   мини-приложение в вашем боте: день с этого компьютера в зашифрованном виде
  brief policy                          политика компании и описание для службы безопасности (Отчёты/Для ИБ.md)
  brief revoke <источник>               отозвать доступ: отключить, убрать его данные в архив, не использовать его обязательства
  brief report [дней=7]                 метрики пилота: встречи, протоколы, обязательства, политика (Отчёты/метрики-ДАТА.md)
  brief support                         архив для поддержки в Загрузки, без писем, сообщений и протоколов
  brief uninstall [да]                  удалить программу (расписание, окружение, помощники в Корзину); данные остаются
Где что лежит:
  ядро и стандартные агенты: эта папка (git), обновляется командой brief update
  настройки, ключи, журнал аудита: ~/.brief (BRIEF_HOME), наружу не уходят
  ваши файлы (брифинги, протоколы, люди, свои агенты): папка из профиля, по умолчанию ~/Brief
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

CORE = Path(__file__).resolve().parent
ROOT = CORE.parent
HOME = Path(os.environ.get("BRIEF_HOME") or (Path.home() / ".brief"))
PROFILE = HOME / "profile.json"
AUDIT = HOME / "audit"
STATE = HOME / "state"
DATA = HOME / "data"
PLATFORM = "mac" if sys.platform == "darwin" else ("windows" if os.name == "nt" else "linux")
if PLATFORM == "windows":
    # расписание запускает Огонька без консоли (pythonw); без этого каждый вызов коннектора или модели
    # открывал бы на экране чёрное окно
    _popen_init = subprocess.Popen.__init__

    def _quiet_init(self, *a, **kw):
        kw["creationflags"] = kw.get("creationflags", 0) | 0x08000000  # CREATE_NO_WINDOW
        _popen_init(self, *a, **kw)
    subprocess.Popen.__init__ = _quiet_init
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
AGENT_LONG_CAPS = {"mail", "voice", "calls"}


# ---------- профиль и коннекторы ----------

def load_profile():
    try:
        return json.loads(PROFILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_profile(p):
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    PROFILE.write_text(json.dumps(p, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    PROFILE.chmod(0o600)


def workspace(p=None):
    """Папка, с которой работает модель. При обезличивании это копия с метками вместо имён и адресов."""
    if os.environ.get("BRIEF_MASK"):
        return Path(os.environ["BRIEF_MASK"]) / "Brief"
    return base_workspace(p)


def base_workspace(p=None):
    """Настоящая папка владельца (в пробном прогоне её копия): в ней справочник людей, реестр и итоговые файлы."""
    if os.environ.get("BRIEF_DRY"):  # пробный прогон: агент работает в копии папки, настоящая не меняется
        return Path(os.environ["BRIEF_DRY"]) / "Brief"
    p = load_profile() if p is None else p
    return Path(os.path.expanduser(p.get("workspace") or "~/Brief"))


_POLICY = None


def get_policy():
    global _POLICY
    if _POLICY is None:
        sys.path.insert(0, str(CORE))
        import policy  # noqa: E402
        _POLICY = policy.Policy(HOME)
    return _POLICY


_MASKER = None


def get_masker(p=None):
    """Таблица меток обезличивания: одна на процесс, сохраняется после каждого использования."""
    global _MASKER
    if _MASKER is None:
        sys.path.insert(0, str(CORE))
        import mask  # noqa: E402
        import people  # noqa: E402
        p = load_profile() if p is None else p
        book = people.Book(base_workspace(p), p.get("name", "")) if get_policy().mask_cfg()["names"] else None
        _MASKER = mask.Masker(DATA / "mask.json", book, get_policy().mask_cfg())
    return _MASKER


def venv_python(windowless=False):
    py = HOME / "venv" / ("Scripts/python.exe" if PLATFORM == "windows" else "bin/python")
    if windowless and PLATFORM == "windows" and py.with_name("pythonw.exe").exists():
        py = py.with_name("pythonw.exe")
    return str(py) if py.exists() else sys.executable


def brief_argv():
    """Как вызвать сам brief из Огонька: на Mac обёрткой из ~/.brief/bin, на Windows прямо через Python."""
    sh = HOME / "bin" / "brief"
    if PLATFORM != "windows" and sh.exists():
        return [str(sh)]
    return [venv_python(), "-I", str(CORE / "brief.py")]


def spawn(argv, log):
    """Запуск отдельным процессом, который переживает родителя (агент из расписания работает дольше tick)."""
    kw = {"stdout": log, "stderr": log, "stdin": subprocess.DEVNULL}
    if PLATFORM == "windows":
        flags = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED_PROCESS, CREATE_NEW_PROCESS_GROUP, CREATE_NO_WINDOW
        try:  # из Планировщика заданий: выйти из его задания, иначе агент закроют вместе с tick
            return subprocess.Popen(argv, creationflags=flags | 0x01000000, **kw)
        except OSError:
            return subprocess.Popen(argv, creationflags=flags, **kw)
    return subprocess.Popen(argv, start_new_session=True, **kw)


def which_first(names, extra=()):
    """Первая найденная программа: из PATH или из известных мест."""
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    for c in extra:
        c = Path(c)
        if "*" in str(c):  # маска может стоять в середине пути: …/claude-code/*/*/claude.app/…
            i = next(n for n, part in enumerate(c.parts) if "*" in part)
            found = sorted(Path(*c.parts[:i]).glob(str(Path(*c.parts[i:]))), key=lambda x: x.stat().st_mtime, reverse=True)
        else:
            found = [c]
        for p in found:
            if p.is_file() and (PLATFORM == "windows" or os.access(p, os.X_OK)):
                return str(p)
    return ""


def claude_bin():
    """Claude Code: отдельно установленный или встроенный в приложение Claude (самый свежий)."""
    h = Path.home()
    if os.environ.get("CLAUDE_BIN"):
        return os.environ["CLAUDE_BIN"]
    if PLATFORM == "windows":
        appdata, local = Path(os.environ.get("APPDATA", h)), Path(os.environ.get("LOCALAPPDATA", h))
        return which_first(["claude.exe", "claude.cmd", "claude"],
                           [h / ".local/bin/claude.exe", appdata / "npm/claude.cmd",
                            local / "AnthropicClaude/app-*/resources/claude-code/claude.exe"])
    return which_first(["claude"], [h / ".local/bin/claude", h / ".claude/local/claude", "/opt/homebrew/bin/claude",
                                    "/usr/local/bin/claude",
                                    h / "Library/Application Support/Claude/claude-code/*/*/claude.app/Contents/MacOS/claude"])


def codex_bin():
    """Codex (подписка ChatGPT): отдельно установленный, встроенный в ChatGPT или в приложение Codex."""
    h = Path.home()
    if os.environ.get("CODEX_BIN"):
        return os.environ["CODEX_BIN"]
    if PLATFORM == "windows":
        appdata, local = Path(os.environ.get("APPDATA", h)), Path(os.environ.get("LOCALAPPDATA", h))
        return which_first(["codex.exe", "codex.cmd", "codex"],
                           [appdata / "npm/codex.cmd", local / "Programs/codex/codex.exe", HOME / "bin/codex.exe"])
    return which_first(["codex"], [h / ".local/share/briefing/bin/codex",
                                   "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex",
                                   "/Applications/Codex.app/Contents/Resources/codex", "/opt/homebrew/bin/codex",
                                   "/usr/local/bin/codex"])


def git_bash():
    """Claude Code на Windows выполняет команды через Git Bash: без него `brief run` агенту недоступен."""
    if PLATFORM != "windows":
        return ""
    if os.environ.get("CLAUDE_CODE_GIT_BASH_PATH"):
        return os.environ["CLAUDE_CODE_GIT_BASH_PATH"]
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramW6432", ""),
                 str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs")):
        p = Path(base) / "Git" / "bin" / "bash.exe"
        if base and p.exists():
            return str(p)
    git = shutil.which("git")
    if git:
        p = Path(git).resolve().parent.parent / "bin" / "bash.exe"
        if p.exists():
            return str(p)
    return ""


def claude_area(ws):
    """Путь рабочей папки в правилах Claude Code: //абсолютный, на Windows в виде //c/Users/..."""
    return area_of(Path(ws).resolve().as_posix())


def area_of(p):
    if re.match(r"^[A-Za-z]:/", p):
        p = p[0].lower() + p[2:]
    return "//" + p.lstrip("/") + "/**"


def connectors():
    out = {}
    for f in sorted((ROOT / "connectors").glob("*/connector.json")):
        try:
            out[f.parent.name] = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            pass
    return out


def connector_env(p):
    env = dict(os.environ)
    env.update({
        "BRIEF_HOME": str(HOME),
        "BRIEF_WORKSPACE": str(base_workspace(p)),
        "BRIEF_TG_DATA": str(p.get("telegram_data") or (DATA / "telegram")),
        "BRIEF_TG_PY": str(ROOT / "connectors/telegram/tg.py"),
        "PYTHONIOENCODING": "utf-8",
    })
    return env


def tg_reading(p):
    """Подключено ли чтение чатов Telegram: вход в аккаунт и выбранные папки (те же файлы, что в tg.py).
    Без него Telegram только доставляет сообщения через бота."""
    data = Path(connector_env(p)["BRIEF_TG_DATA"])
    return "telegram" in bound("tg", p) and (data / "briefing.session").exists() and (data / "access.json").exists()


POLICY_NOTE = ("\n\n## Правила компании\n"
               "Ответ команды `run` с полем `запрещено_политикой`: это действие или источник запрещены компанией. Не повторяй, "
               "не ищи обход, в сообщении владельцу одной строкой: что не сделано и что запрещено политикой. "
               "Поле `ждёт_подтверждения`: действие не выполнено и ждёт согласия владельца; в сообщение ему добавь строку из "
               "`как_подтвердить` дословно, сам не подтверждай. Поле `скрыто_политикой`: часть писем или сообщений скрыта по "
               "правилам компании; о скрытом не догадывайся и не упоминай его содержание.\n")
MASK_NOTE = ("\nИмена, адреса, телефоны и номера в данных заменены метками вида [Ч3], [почта2], [тел1], [номер1]. "
             "Метка всегда означает одно и то же. Пиши метки как есть, не расшифровывай: владелец получит настоящие имена. "
             "Если человек в фразе стоит не в именительном падеже, допиши к метке падеж через черту, имя подставится "
             "в нём: р родительный («у [Ч3|р]», «от [Ч3|р]»), д дательный («написать [Ч3|д]»), в винительный "
             "(«позвать [Ч3|в]»), т творительный («встреча с [Ч3|т]»), п предложный («о [Ч3|п]»). "
             "Не добавляй к метке своё имя или обращение («Паши [Ч3]»): метка уже и есть имя.\n")
TG_OFF_NOTE = ("\n\nЧтение чатов Telegram у владельца не подключено: команды `run tg inbox`, `sent`, `saved`, `find`, "
               "`links`, `channels` ничего не вернут, не вызывай их. Раздел Telegram пропусти и напиши одной строкой "
               "«Telegram: чтение чатов не подключено». Сообщение владельцу через `run tg notify` работает как обычно.\n")


def bound(cap, p):
    """Какие коннекторы подключены к возможности. Задачи можно вести сразу в нескольких системах: первая основная."""
    v = (p.get("connectors") or {}).get(cap)
    return [x for x in (v if isinstance(v, list) else [v]) if x]


def bound_pairs(p):
    return [(cap, cid) for cap in (p.get("connectors") or {}) for cid in bound(cap, p)]


def resolve(cap, p, cid=None):
    """Возможность (mail, tasks…) в команду запуска по профилю. Ошибка понятным текстом, если не подключено."""
    cid = cid or next(iter(bound(cap, p)), None)
    if not cid:
        raise LookupError(f"«{cap}» не подключено: brief connectors покажет, что можно подключить")
    spec = connectors().get(cid)
    if not spec or cap not in spec.get("provides", {}):
        raise LookupError(f"коннектор {cid} не умеет «{cap}»")
    if PLATFORM not in spec.get("platforms", [PLATFORM]):
        raise LookupError(f"коннектор {spec.get('title', cid)} не работает на этой системе")
    parts = spec["provides"][cap].split()
    script = ROOT / "connectors" / cid / parts[0]
    if script.suffix == ".py":
        argv = [venv_python(), "-I", str(script)]
    elif script.suffix == ".sh":
        argv = ["/bin/bash", str(script)]
    else:
        argv = [str(script)]
    return cid, spec, argv + parts[1:]


# ---------- журнал аудита ----------

SAFE_ARG = re.compile(r"[A-Za-z0-9_.:+-]{1,40}")


def audit_arg(a):
    """В журнал только команды, числа и номера. Поисковые слова (имена, темы), адреса и имена файлов
    не пишем: журнал уходит в архив поддержки и смотрится службой безопасности, переписки в нём быть не должно."""
    a = str(a)
    if SAFE_ARG.fullmatch(a):
        return a
    if "/" in a or "\\" in a:
        ext = Path(a).suffix.lower()
        return f"<файл{(' ' + ext) if re.fullmatch(r'[.][a-z0-9]{1,5}', ext) else ''}>"
    return f"<текст, {len(a)} симв.>"


def audit_path(rel):
    """Путь в рабочей папке: только папка верхнего уровня (имя файла бывает именем человека)."""
    parts = Path(str(rel)).parts
    return parts[0] + ("/<файл>" if len(parts) > 1 else "") if parts else ""


def audit(event, **kw):
    """Одна строка JSON на действие: кто (агент), что вызвал, какие команды, сколько получил. Содержимое,
    поисковые слова, адреса и имена файлов не пишем (audit_arg)."""
    if isinstance(kw.get("args"), list):
        kw["args"] = [audit_arg(a) for a in kw["args"]]
    if isinstance(kw.get("path"), str):
        kw["path"] = audit_path(kw["path"])
    AUDIT.mkdir(mode=0o700, parents=True, exist_ok=True)
    row = {"at": datetime.now().isoformat(timespec="seconds"), "agent": os.environ.get("BRIEF_AGENT") or os.environ.get("BRIEF_ACTOR") or "человек",
           "event": event, **kw}
    with open(AUDIT / f"{datetime.now():%Y-%m-%d}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def cmd_run(args, capture=False, timeout=None):
    """brief run <возможность> …: запуск коннектора с записью в журнал аудита."""
    if not args:
        sys.exit("brief run <возможность> <аргументы>; список: brief connectors")
    cap, rest = args[0], list(args[1:])
    p = load_profile()
    if cap == "date":
        out = datetime.now().astimezone().strftime("%A %d.%m.%Y %H:%M %Z")
        return (0, out) if capture else print(out)
    if cap in BUILTIN:
        code, out, err = run_builtin(cap, rest, p, timeout)
    else:
        code, out, err = run_connector(cap, rest, p, timeout)
    if capture:
        return code, out if out.strip() else (err.strip()[-2000:] or "")
    out = spill(cap, out)
    sys.stdout.write(out if out.endswith("\n") or not out else out + "\n")
    if err.strip() and code:
        sys.stderr.write(err)
    sys.exit(code)


def run_connector(cap, rest, p, timeout):
    try:
        cids = bound(cap, p)
        if len(cids) > 1:
            return run_many(cap, cids, rest, p, timeout)
        return run_one(cap, None, rest, p, timeout)
    except LookupError as e:
        return 1, json.dumps({"error": str(e)}, ensure_ascii=False), ""


BUILTIN = {"people": "справочник людей", "commitments": "реестр обязательств", "approvals": "подтверждения владельца",
           "focus": "три главных дела на сегодня", "decisions": "решения из протоколов и договорённости без хозяина",
           "touch": "важные люди, с кем давно не было контакта", "meetings": "встречи без повестки или пользы на неделю",
           "handover": "пакет передачи дел заместителю", "report": "черновик отчёта наверх за неделю",
           "asks": "просьбы к сроку во входящих и один и тот же вопрос от разных людей"}


def board_sh(ui=False):
    """Команда brief run для доски окна (core/ui.py) внутри этого процесса: ответ JSON, ошибка тоже JSON."""
    def sh(args, timeout=300):
        code, out = cmd_run(list(args[1:]), capture=True, timeout=timeout)
        try:
            return json.loads(out)
        except ValueError:
            return {"error": (out or "").strip()[-300:] or f"код {code}"}
    return sh


def core_ui():
    """Доска окна и фокус дня из ядра: ui.py импортирует brief, пусть это будет этот же модуль."""
    sys.path.insert(0, str(CORE))
    sys.modules.setdefault("brief", sys.modules[__name__])
    import ui  # noqa: E402
    import focus  # noqa: E402
    return ui, focus


def focus_today():
    """brief run focus: три главных дела на сегодня с причиной и сколько дел остаётся фоном."""
    ui, focus = core_ui()
    b = ui.board(board_sh())
    out = focus.pick(b, b.get("focus_skip") or [])
    out["three"] = [{k: x[k] for k in ("title", "who", "due", "time", "why")} for x in out["three"]]
    out["clashes"] = [{"at": c["at"], "text": c["text"]} for c in b.get("clashes") or []]
    if b.get("errors"):
        out["errors"] = b["errors"]
    return 0, json.dumps(out, ensure_ascii=False, indent=1)


def decisions_run(rest, p):
    """brief run decisions [вопрос…] | unowned: журнал решений из протоколов и договорённости без хозяина или срока.
    Для «без хозяина» сверяется с задачами (открытыми и закрытыми за 60 дней) и с тем, что владелец уже разобрал."""
    ui, _ = core_ui()
    import decisions as D  # noqa: E402
    protos = D.protocols(base_workspace(p), p.get("name", ""))
    q = " ".join(rest).strip()
    if q and q != "unowned":
        return 0, json.dumps({"query": q, "decisions": D.search(D.journal(protos), q)}, ensure_ascii=False, indent=1)
    sh, tasks = board_sh(), []
    if "tasks" in {c for c, _ in bound_pairs(p)}:
        tl, dl = sh(["run", "tasks", "list", "21", "all"], 90), sh(["run", "tasks", "done", "60"], 90)
        tasks = [t for k in ("due", "agent_lists_undated", "undated_other") for t in (tl.get(k) or [] if isinstance(tl, dict) else [])]
        tasks += [{**t, "done": True} for t in (dl.get("completed") or [] if isinstance(dl, dict) else [])]
    out = {"unowned": D.unowned(protos, tasks, ui.load_state().get("decided") or {})}
    if not q:
        out["decisions"] = D.journal(protos)[:30]
    return 0, json.dumps(out, ensure_ascii=False, indent=1)


def touch_run(p):
    """brief run touch: важные люди из «Люди/_важные.md», последний контакт и пора ли выйти на связь."""
    ui, _ = core_ui()
    import decisions as D  # noqa: E402
    import touch as T  # noqa: E402
    import commitments as C  # noqa: E402
    w, book = base_workspace(p), ui.book()
    prom = [ui.commit_view(x) for x in C.Registry(w, book).items if x.get("status") in ("open", "check")]
    res = T.scan(board_sh(), w, book, D.protocols(w, p.get("name", "")), prom)
    return 0, json.dumps(res, ensure_ascii=False, indent=1)


def docs_run(cap, rest, p):
    """brief run meetings | handover <дней|ГГГГ-ММ-ДД> [кому] | report [дней] | asks [fresh]: то же, что окно."""
    ui, _ = core_ui()
    sh = board_sh()
    if cap == "meetings":
        return 0, json.dumps({"meetings": ui.board(sh).get("meet_check") or []}, ensure_ascii=False, indent=1)
    if cap == "asks":  # brief run asks [fresh]: найденное за последний час или новый поиск (несколько минут)
        ui.last_board(sh)  # задачи нужны, чтобы не предлагать то, что уже стоит
        r = ui.inbound(sh, "fresh" in rest, wait=True)
        return 0, json.dumps({k: r[k] for k in ("at", "asks", "same", "errors")}, ensure_ascii=False, indent=1)
    if cap == "report":
        days = int(rest[0]) if rest and rest[0].isdigit() else 7
        return 0, json.dumps(ui.weekly_report(sh, days), ensure_ascii=False, indent=1)
    if not rest:
        return 1, json.dumps({"error": "brief run handover <дней или ГГГГ-ММ-ДД> [кому]"}, ensure_ascii=False)
    end = (datetime.now().date() + timedelta(days=int(rest[0]))).isoformat() if rest[0].isdigit() else rest[0]
    who = " ".join(rest[1:]).strip()
    if who:
        person, err = ui.book().who(who)
        who = person["id"] if person else who
    r = ui.handover(sh, end, who)
    return (1 if r.get("error") else 0), json.dumps(r, ensure_ascii=False, indent=1)


def run_builtin(cap, rest, p, timeout):
    """Возможности самого Огонька, а не коннектора: справочник людей и реестр обязательств.
    Данные в рабочей папке (в пробном прогоне это её копия), в журнал пишется то же, что у коннекторов."""
    sys.path.insert(0, str(CORE))
    import people  # noqa: E402
    import commitments  # noqa: E402
    t0 = time.time()
    ws = base_workspace(p)
    if os.environ.get("BRIEF_MASK"):
        rest = unmask_args(rest, p)
    try:
        ws.mkdir(parents=True, exist_ok=True)
        if cap == "focus":
            code, out = focus_today()
        elif cap == "decisions":
            code, out = decisions_run(rest, p)
        elif cap == "touch":
            code, out = touch_run(p)
        elif cap in ("meetings", "handover", "report", "asks"):
            code, out = docs_run(cap, rest, p)
        elif cap == "approvals":
            import governance  # noqa: E402
            code, out = governance.approvals(sys.modules[__name__], rest, p)
        elif cap == "people":
            code, out = people.command(rest, ws, p.get("name", ""))
        else:
            def tasks(args):  # статусы задач для сверки: тот же путь, что у агента, с журналом
                code, out, _ = run_connector("tasks", args, p, timeout)
                return code, out
            via = None
            if rest[:1] == ["add"] and os.environ.get("BRIEF_AGENT") and os.environ.get("BRIEF_RUN_T0"):
                import governance  # noqa: E402
                via = governance.connectors_used(sys.modules[__name__], os.environ["BRIEF_AGENT"],
                                                 float(os.environ["BRIEF_RUN_T0"]))
            code, out = commitments.command(rest, ws, p.get("name", ""), tasks, via)
    except Exception as e:  # сбой в данных справочника не должен ронять агента целиком
        code, out = 1, json.dumps({"error": f"{cap}: {type(e).__name__}: {e}"}, ensure_ascii=False)
    if os.environ.get("BRIEF_MASK"):
        global _MASKER
        _MASKER = None  # справочник мог пополниться: новые имена тоже должны закрываться
        m = get_masker(p)
        out = m.mask(out)
        m.save()
    audit("run", cap=cap, connector="ядро", args=[a if len(a) < 80 else a[:77] + "…" for a in rest[:6]],
          code=code, bytes=len(out), ms=int((time.time() - t0) * 1000))
    return code, out, ""


SPILL = 25000  # длиннее Claude Code агенту не показывает, а прячет в свой файл вне рабочей папки


def spill(cap, out, limit=SPILL):
    """Длинный ответ коннектора агенту: целиком в файл .tmp рабочей папки, в ответе путь и начало.
    Так агент дочитывает его своим чтением файлов, а не теряет хвост (так было с длинным списком созвонов)."""
    if len(out) <= limit or not os.environ.get("BRIEF_AGENT"):
        return out
    try:
        out = json.dumps(json.loads(out), ensure_ascii=False, indent=1)  # по строкам: файл читается частями
    except ValueError:
        pass
    d = workspace() / ".tmp"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"ответ-{cap}-{datetime.now():%H%M%S}-{os.getpid()}.json"
    f.write_text(out, encoding="utf-8")
    return json.dumps({"ответ_в_файле": str(f), "символов": len(out), "строк": out.count("\n") + 1,
                       "как_читать": "ответ длинный и целиком лежит в этом файле внутри рабочей папки: прочитай его, "
                                     "при необходимости частями по строкам; команду повторять не нужно",
                       "начало": out[:1500]}, ensure_ascii=False, indent=1)


def refuse(cap, cid, rest, why, text):
    audit("отказ", cap=cap, connector=cid, args=[a if len(a) < 80 else a[:77] + "…" for a in rest[:3]], why=why)
    return 1, json.dumps({"error": text, "запрещено_политикой": why.startswith("политика")}, ensure_ascii=False), ""


def run_one(cap, cid, rest, p, timeout):
    cid, spec, argv = resolve(cap, p, cid)
    pol = get_policy()
    if not pol.source_allowed(cap, cid):
        return refuse(cap, cid, rest, "политика: источник запрещён",
                      f"«{spec.get('title', cid)}» запрещено политикой компании: этот источник не используется")
    if os.environ.get("BRIEF_AGENT") and rest and rest[0] in spec.get("setup_only", []):
        audit("отказ", cap=cap, args=rest[:3], why="команда настройки")
        return 1, json.dumps({"error": f"«{cap} {rest[0]}» делает только человек при настройке"}, ensure_ascii=False), ""
    is_write, sub = writes(spec, cap, rest), (rest[0] if rest else "")
    mode = "auto"
    if is_write:
        mode = pol.action(cap, sub)
        if cap == "tg" and sub == "notify":  # сообщение самому владельцу: подтверждать нечего, решает только канал
            mode = "auto" if pol.notify_allowed("telegram") and mode != "deny" else "deny"
        if mode == "deny":
            return refuse(cap, cid, rest, "политика: действие запрещено",
                          f"«{cap} {sub}» запрещено политикой компании: не выполняй и не обходи, одной строкой сообщи владельцу")
    if os.environ.get("BRIEF_MASK") and is_write:
        rest = unmask_args(rest, p)  # во внешний мир (задачи, черновики, бот) уходят настоящие имена
    if os.environ.get("BRIEF_DRY") and is_write:
        return dry_record(cap, cid, rest, p)
    if is_write and mode == "confirm" and os.environ.get("BRIEF_AGENT") and not os.environ.get("BRIEF_APPROVED"):
        sys.path.insert(0, str(CORE))
        import governance  # noqa: E402
        return governance.queue(sys.modules[__name__], cap, cid, sub, rest, p)
    t0 = time.time()
    here = workspace(p)
    try:
        r = subprocess.run(argv + rest, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           env=connector_env(p), cwd=str(here) if here.exists() else None,
                           timeout=timeout)
        code, out, err = r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        code, out, err = 124, json.dumps({"error": f"{cap}: не ответил за {timeout} с"}, ensure_ascii=False), ""
    hidden = 0
    if not is_write:
        out, hidden = pol.filter(out)
        if cap == "voice" and os.environ.get("BRIEF_AGENT"):
            remember_memos(out)
    masked = 0
    if os.environ.get("BRIEF_MASK"):
        m = get_masker(p)
        before = m.count
        m.learn(out)  # новые люди из ответа (отправители, участники) получают метку до того, как ответ уйдёт модели
        out = m.mask(out)
        masked = m.count - before
        m.save()
    audit("run", cap=cap, connector=cid, args=[a if len(a) < 80 else a[:77] + "…" for a in rest[:6]],
          code=code, bytes=len(out), ms=int((time.time() - t0) * 1000),
          **({"hidden": hidden} if hidden else {}), **({"masked": masked} if masked else {}))
    if code == 0 and cap == "tg" and rest[:1] == ["notify"] and len(rest) > 1:
        feed_save(rest[1])
    return code, out, err


def unmask_args(rest, p):
    """Аргументы записи из копии с метками: файл читаем, метки меняем на настоящие значения и кладём рядом
    с настоящей папкой (.tmp), строку меняем на месте."""
    m = get_masker(p)
    out = []
    for a in rest:
        f = Path(a).expanduser()
        f = f if f.is_absolute() else workspace(p) / f
        if f.is_file():
            dst = base_workspace(p) / ".tmp" / f"real-{os.getpid()}-{f.name}"
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(m.unmask(f.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")
            out.append(str(dst))
        else:
            out.append(m.unmask(a))
    return out


def remember_memos(out):
    """Что владелец сам прислал боту за последние часы: по этому проверяется его «подтверди N»,
    чтобы агент не мог подтвердить действие сам за владельца."""
    try:
        memos = json.loads(out).get("memos") or []
    except (ValueError, AttributeError):
        return
    f = STATE / "voice-recent.json"
    try:
        old = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = []
    cutoff = time.time() - 6 * 3600
    rows = [x for x in old if x.get("t", 0) > cutoff]
    rows += [{"t": time.time(), "text": str(m.get("text") or "")[:500], "key": m.get("key", ""),
              **({"forwarded": True} if "переслано" in str(m.get("source", "")) else {})}
             for m in memos if isinstance(m, dict)]
    STATE.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(rows[-200:], ensure_ascii=False), encoding="utf-8")
    f.chmod(0o600)


FEED = HOME / "state" / "лента"
FEED_DAYS = 30


def feed_save(path):
    """Копия сообщения, ушедшего владельцу в Telegram, для ленты на главной Огонька.
    Лежит только на этом компьютере, рядом с настройками, и через 30 дней удаляется."""
    try:
        text = Path(path).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return
    if not text:
        return
    FEED.mkdir(mode=0o700, parents=True, exist_ok=True)
    now = datetime.now()
    f = FEED / f"{now:%Y-%m-%d}.jsonl"
    row = {"at": now.isoformat(timespec="seconds"), "agent": os.environ.get("BRIEF_AGENT") or "",
           "kind": os.environ.get("BRIEF_FEED_KIND") or "", "text": text}
    with open(f, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    f.chmod(0o600)
    old = f"{now - timedelta(days=FEED_DAYS):%Y-%m-%d}"
    for g in FEED.glob("*.jsonl"):
        if g.stem < old:
            g.unlink()


def feed(days=7):
    """Сообщения за последние дни, новые первыми."""
    since = f"{datetime.now() - timedelta(days=days - 1):%Y-%m-%d}"
    rows = []
    for g in sorted(FEED.glob("*.jsonl")) if FEED.exists() else []:
        if g.stem < since:
            continue
        for x in g.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(x))
            except ValueError:
                pass
    return sorted(rows[::-1], key=lambda r: r.get("at", ""), reverse=True)  # в одну секунду: позднее в файле выше


def agent_status(p=None):
    """Для главной: когда каждый агент последний раз отработал и когда пойдёт следующий раз."""
    sys.path.insert(0, str(CORE))
    import schedule  # noqa: E402
    p = load_profile() if p is None else p
    last = {}
    for g in sorted(AUDIT.glob("*.jsonl"))[-8:] if AUDIT.exists() else []:
        for x in g.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(x)
            except ValueError:
                continue
            if r.get("event") == "finish" and not r.get("dry") and r.get("agent"):
                last[r["agent"]] = {"at": r.get("at"), "ok": bool(r.get("ok"))}
    now = datetime.now().replace(second=0, microsecond=0)
    out = []
    for name, md in agent_files(p).items():
        s = agent_settings(name, md, p)
        nxt = None
        if s["on"] and s["schedule"]:
            t = now
            for _ in range(8 * 24 * 60):
                t += timedelta(minutes=1)
                if schedule.due(s["schedule"], t):
                    nxt = t.isoformat(timespec="minutes")
                    break
        out.append({"id": name, "title": s["title"], "on": s["on"], "last": last.get(name), "next": nxt})
    day = ["morning-briefing", "meeting-prep", "meeting-card", "after-call", "bot-inbox", "evening-review", "weekly-review",
           "weekly-report", "inbox-asks", "channels-digest"]
    return sorted(out, key=lambda a: (day.index(a["id"]) if a["id"] in day else len(day), a["title"]))  # в порядке дня


def writes(spec, cap, rest):
    """Команда что-то отправляет или меняет (connector.json, поле writes): в пробном прогоне её не выполняем."""
    w = (spec.get("writes") or {}).get(cap)
    return w is not None and ("*" in w or bool(rest) and rest[0] in w)


def dry_record(cap, cid, rest, p):
    """Пробный прогон: вместо отправки записываем, что агент сделал бы, вместе с содержимым файла."""
    row = {"cap": cap, "connector": cid, "args": [a[:200] for a in rest[:4]]}
    for a in rest:
        f = Path(a).expanduser()
        f = f if f.is_absolute() else workspace(p) / f
        if f.is_file():
            text = f.read_text(encoding="utf-8", errors="replace")[:20000]
            try:
                row["content"] = json.loads(text)
            except ValueError:
                row["content"] = text
            break
    with open(Path(os.environ["BRIEF_DRY"]) / "действия.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    audit("пробно", cap=cap, connector=cid, args=[a if len(a) < 80 else a[:77] + "…" for a in rest[:3]])
    return 0, json.dumps({"ok": True, "dry_run": "пробный прогон: не выполнено, записано в отчёт"}, ensure_ascii=False), ""


def run_many(cap, cids, rest, p, timeout):
    """Возможность подключена к нескольким системам (задачи в Напоминаниях и в Битрикс24).
    Чтение собирает ответы всех систем; запись идёт в основную или в ту, что указана в пункте полем "system"."""
    sub = rest[0] if rest else ""
    specs = {c: connectors().get(c, {}) for c in cids}

    def parsed(out):
        try:
            return json.loads(out)
        except ValueError:
            return out.strip()

    results, codes = {}, []
    if sub in ("add", "complete", "retime") and len(rest) > 1:
        src = Path(rest[1]).expanduser()
        try:
            data = json.loads(src.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            return 1, json.dumps({"error": f"не прочитал {src.name}: {e}"}, ensure_ascii=False), ""
        items = data.get("items", []) if isinstance(data, dict) else data
        groups = {}
        for it in items:
            c = it.pop("system", None) if isinstance(it, dict) else None
            groups.setdefault(c if c in cids else cids[0], []).append(it)
        for c, its in groups.items():
            part = src.with_name(f".{c}-{src.name}")
            part.write_text(json.dumps({**data, "items": its} if isinstance(data, dict) else its, ensure_ascii=False),
                            encoding="utf-8")
            try:
                code, out, _ = run_one(cap, c, [sub, str(part), *rest[2:]], p, timeout)
            finally:
                part.unlink(missing_ok=True)
            results[c], codes = parsed(out), codes + [code]
    elif sub in ("", "list", "done"):
        for c in cids:
            code, out, _ = run_one(cap, c, rest, p, timeout)
            results[c], codes = parsed(out), codes + [code]
    else:  # команда, которую умеет одна из систем (proposals, confirm у Битрикс24)
        own = next((c for c in cids if re.search(rf"\b{re.escape(sub)}\b", specs[c].get("usage", {}).get(cap, ""))), cids[0])
        return run_one(cap, own, rest, p, timeout)
    names = ", ".join(f"{c} ({specs[c].get('title', c)})" for c in cids)
    results["как_устроено"] = (f"Задачи ведутся в нескольких системах: {names}. Новые идут в {cids[0]}. "
                               "Чтобы добавить, закрыть или перенести задачу в другой системе, укажи в пункте "
                               "\"system\": \"<ключ системы>\".")
    return (0 if all(c == 0 for c in codes) else 1), json.dumps(results, ensure_ascii=False, indent=1), ""


def cmd_audit(args):
    days = int(args[0]) if args else 1
    rows = []
    for i in range(days - 1, -1, -1):
        f = AUDIT / f"{(datetime.now() - timedelta(days=i)):%Y-%m-%d}.jsonl"
        if f.exists():
            rows += [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]
    if not rows:
        print("За этот срок агенты ничего не вызывали.")
        return
    for r in rows:
        what = {"run": f"{r.get('cap')} {' '.join(r.get('args', []))}  ({r.get('bytes', 0)} байт, код {r.get('code')})",
                "read": f"прочитал файл {r.get('path')}", "write": f"записал файл {r.get('path')} ({r.get('bytes', 0)} байт)",
                "model": f"модель {r.get('model')}: отправлено {r.get('sent', 0)} симв., получено {r.get('got', 0)}",
                "start": f"старт, модель {r.get('runtime')} {r.get('model', '')}" + (", пробный прогон" if r.get("dry") else ""),
                "finish": ("закончил" if r.get("ok") else "закончил с ошибкой") + (" пробный прогон" if r.get("dry") else ""),
                "пробно": f"пробно, не выполнено: {r.get('cap')} {' '.join(r.get('args', []))}",
                "отказ": f"ОТКАЗАНО:{r.get('cap', '')} {' '.join(r.get('args', []))} {r.get('path', '')} ({r.get('why')})",
                }.get(r["event"], json.dumps(r, ensure_ascii=False))
        print(f"{r['at'][5:16].replace('T', ' ')}  {r['agent']:<16} {what}")


# ---------- агенты ----------

def agent_files(p):
    """Стандартные агенты из ядра; свои и изменённые лежат в <папка>/Агенты и имеют приоритет."""
    found = {f.stem: f for f in sorted((ROOT / "agents").glob("*.md"))}
    own = workspace(p) / "Агенты"
    if own.exists():
        found.update({f.stem: f for f in sorted(own.glob("*.md")) if not f.name.startswith("_")})
    return found


def header(md):
    m = re.match(r"---\n(.*?)\n---\n", md.read_text(encoding="utf-8"), re.S)
    out = {}
    for line in (m.group(1).splitlines() if m else []):
        k, _, v = line.partition(":")
        out[k.strip()] = v.strip().strip('"')
    return out


def agent_settings(name, md, p):
    h = header(md)
    a = (p.get("agents") or {}).get(name, {})
    return {"title": h.get("title", name), "schedule": a.get("schedule", h.get("schedule", "")),
            "on": a.get("on", False), "runtime": a.get("runtime") or p.get("runtime") or {"kind": "codex"},
            "source": "свой" if md.parent.name == "Агенты" else "стандартный", "description": h.get("description", ""),
            "fallback": h.get("fallback", ""), "needs": h.get("needs", ""), "builtin": h.get("builtin", "")}


def render(md, p):
    body = re.sub(r"\A---\n.*?\n---\n", "", md.read_text(encoding="utf-8"), count=1, flags=re.S)
    body = body.replace("{ИМЯ}", p.get("name") or "владелец компьютера").replace("{ПАПКА}", str(workspace(p)))
    body = body.replace("{ПОМОЩНИК}", p.get("assistant_name") or "Огонёк")
    if "telegram" in bound("tg", p) and not tg_reading(p):
        body += TG_OFF_NOTE
    if get_policy().active:
        body += POLICY_NOTE
    if os.environ.get("BRIEF_MASK"):
        body += MASK_NOTE  # чтение чатов по желанию: агент честно пишет, что его нет, а не падает
    if p.get("gender") == "f":
        pairs = json.loads((ROOT / "templates/род-ж.json").read_text(encoding="utf-8")) \
            if (ROOT / "templates/род-ж.json").exists() else []
        for a, b in pairs:
            body = body.replace(a, b)
    return body


def notify(text, p, kind="сбой", local=False):
    """Служебное сообщение владельцу от самого Огонька (не от модели): о сбое, задержке, сводка без модели.
    Не дошло до Telegram (нет интернета, бот недоступен): то же уведомлением на самом компьютере, иначе о сбое
    никто не узнает. local=True: на компьютере в любом случае (то, что человек должен увидеть сразу)."""
    f = STATE / f"notify-{os.getpid()}.txt"
    STATE.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")
    os.environ["BRIEF_FEED_KIND"] = kind  # в ленте на главной такие сообщения помечены
    try:
        code, _ = cmd_run(["tg", "notify", str(f)], capture=True, timeout=120)
    finally:
        os.environ.pop("BRIEF_FEED_KIND", None)
        f.unlink()
    if code != 0 or local:
        local_alert(text, p)
    return code


def local_alert(text, p=None):
    """Уведомление в углу экрана этого компьютера, мимо Telegram. Никогда не падает: это последний канал."""
    try:
        if not get_policy().notify_allowed("computer"):
            return
    except Exception:  # noqa: BLE001: политика не читается, а уведомить всё равно надо
        pass
    title = ((p or {}).get("assistant_name") or "Огонёк") if isinstance(p, dict) else "Огонёк"
    text = re.sub(r"<[^>]+>", "", text or "").strip()
    short = text if len(text) <= 240 else text[:237] + "…"
    audit("уведомление на компьютере", chars=len(text))
    try:
        if os.environ.get("BRIEF_ALERT_FILE"):  # тесты: вместо окна в файл
            with open(os.environ["BRIEF_ALERT_FILE"], "a", encoding="utf-8") as fh:
                fh.write(f"{title}: {text}\n=====\n")
        elif PLATFORM == "mac":
            subprocess.run(["osascript", "-e", "on run a\ndisplay notification (item 2 of a) with title (item 1 of a) "
                            "sound name \"Glass\"\nend run", title, short], capture_output=True, timeout=30)
        elif PLATFORM == "windows":  # всплывающее окно у часов; на настоящем Windows не проверено
            ps = ("Add-Type -AssemblyName System.Windows.Forms; $n = New-Object System.Windows.Forms.NotifyIcon; "
                  "$n.Icon = [System.Drawing.SystemIcons]::Information; $n.Visible = $true; "
                  "$n.ShowBalloonTip(15000, $env:BRIEF_ALERT_T, $env:BRIEF_ALERT_X, 'Info'); "
                  "Start-Sleep -Seconds 16; $n.Dispose()")
            subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                             env=dict(os.environ, BRIEF_ALERT_T=title, BRIEF_ALERT_X=short))
    except Exception:  # noqa: BLE001
        pass


def cmd_alert(args):
    """brief alert [текст]: проверить, что уведомления Огонька видны на этом компьютере."""
    local_alert(" ".join(args) or "Так выглядит уведомление, если Telegram недоступен.", load_profile())


OFFLINE = re.compile(r"enotfound|can't reach the api|nodename nor servname|getaddrinfo|name or service not known|"
                     r"temporary failure in name resolution|network is unreachable|no route to host|"
                     r"routing discovery failed|нет связи с telegram|errno 8\b|errno -[23]\b|errno 11001", re.I)


def offline_alert(agent, why, p):
    """Частый агент пропущен, потому что компьютер не выходит в интернет. Telegram тоже недоступен, поэтому
    говорим уведомлением на компьютере, и не чаще раза в 6 часов на все агенты сразу."""
    if failures("связь", ["offline"]):
        who = p.get("assistant_name") or "Огонёк"
        local_alert(f"{who} не может выйти в интернет, поэтому агенты не работают и сообщения в Telegram не уходят. "
                    f"Проверьте Wi-Fi и VPN. Подробно: {why[:120]}", p)


def recorder_check(p):
    """Перед созвоном: запись идёт только если программа записи открыта (Anarlog сам не запускается). Встреча со
    ссылкой на видеосвязь через 0-40 минут, а программа не открыта: предупредить один раз на встречу."""
    if "calls-anarlog" not in as_list(p.get("connectors", {}).get("calls")):
        return
    code, out = cmd_run(["calendar", "1"], capture=True, timeout=120)
    try:
        events = json.loads(out).get("events", []) if code == 0 else []
    except ValueError:
        events = []
    now = datetime.now().astimezone()
    soon = []
    for e in events:
        try:
            start = datetime.fromisoformat(e["start"])
        except (KeyError, ValueError):
            continue
        where = " ".join(str(e.get(k) or "") for k in ("links", "location", "notes"))
        if e.get("canceled") or e.get("all_day") or not VIDEO.search(where):
            continue
        if timedelta(minutes=-5) <= start - now <= timedelta(minutes=40):
            soon.append((f"{e.get('title', '')}|{e['start']}", start, e.get("title") or "встреча"))
    if not soon:
        return
    f = STATE / "recorder.json"
    try:
        told = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        told = []
    soon = [x for x in soon if x[0] not in told]
    if not soon:
        return
    code, out = cmd_run(["calls", "status"], capture=True, timeout=60)
    try:
        if code == 0 and json.loads(out).get("running"):
            return
    except ValueError:
        pass
    key, start, title = soon[0]
    who = p.get("assistant_name") or "Огонёк"
    notify(f"{who}: в {start:%H:%M} «{title}», а Anarlog не открыт: созвон не запишется, протокола не будет. "
           "Откройте Anarlog и включите запись.", p, kind="напоминание", local=True)
    STATE.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps((told + [k for k, _, _ in soon])[-200:], ensure_ascii=False), encoding="utf-8")


VIDEO = re.compile(r"zoom\.us|ktalk\.ru|telemost|meet\.google|teams\.microsoft|teams\.live|webex|jazz\.sber|"
                   r"salutejazz|dion\.vc|vk\.com/call|calls\.vk|mts-link|webinar\.ru|trueconf|bigbluebutton|whereby", re.I)


LOG_DAYS = 14


def private(ws):
    """Рабочая папка с брифингами, досье и журналами: открыта только владельцу компьютера."""
    for d in (ws, ws / "Журнал"):
        if d.exists() and d.stat().st_mode & 0o077:
            d.chmod(0o700)


def prune_logs(logroot):
    """Журналы агентов храним две недели, общий журнал запуска режем до последних 200 КБ."""
    cutoff = time.time() - LOG_DAYS * 86400
    for f in logroot.glob("*/*.log"):
        if f.stat().st_mtime < cutoff:
            f.unlink(missing_ok=True)
    big = logroot / "launchd.log"
    if big.exists() and big.stat().st_size > 1_000_000:
        big.write_bytes(big.read_bytes()[-200_000:])


def cmd_agent(args):
    if not args:
        sys.exit("brief agent <агент> [force] [dry]; список: brief agents")
    flags = [x.lstrip("-") for x in args[1:]]
    if set(flags) - {"dry", "force"}:  # опечатка во флаге не должна превращать пробу в настоящий прогон
        sys.exit(f"неизвестный флаг: {' '.join(args[1:])}; можно: force, dry")
    name, dry = args[0], "dry" in flags
    force = dry or "force" in flags
    p = load_profile()
    files = agent_files(p)
    if name not in files:
        sys.exit(f"нет агента {name}; список: brief agents")
    s = agent_settings(name, files[name], p)
    if dry:
        drydir, snap = dry_start(name, workspace(p))
        logdir = drydir
    ws = workspace(p)
    if not dry:
        private(ws)
        logdir = ws / "Журнал" / name
        prune_logs(ws / "Журнал")
    logdir.mkdir(parents=True, exist_ok=True)
    log = logdir / f"{datetime.now():%Y-%m-%d}.log"

    def say(msg):
        with open(log, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now():%F %T}] {msg}\n")

    lock = STATE / "locks" / name
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        lock.mkdir()
    except FileExistsError:
        if time.time() - lock.stat().st_mtime < 3 * 3600:
            say("уже идёт, пропуск")
            if dry:
                dry_report(name, s, 1, "Этот агент сейчас уже работает. Попробуйте через несколько минут.", snap)
            return
    os.environ["BRIEF_AGENT"] = name
    sys.path.insert(0, str(CORE))
    import governance  # noqa: E402
    me = sys.modules[__name__]
    try:
        if not dry:
            for e in governance.policy_sync(me, p):  # компания убрала источник: отозвать до того, как агент его прочтёт
                notify(f"{p.get('assistant_name') or 'Огонёк'}: доступ к «{e['target']}» отозван политикой компании. "
                       f"Файлов убрано в архив: {e['files']}, обязательств больше не используется: {len(e['commitments'])}.",
                       p, kind="сбой", local=True)
            p = load_profile()
        if "tg-read" in s["needs"].split() and not tg_reading(p):  # агенту нечего делать без чтения чатов
            say("пропуск: чтение чатов Telegram не подключено")
            if dry:
                dry_report(name, s, 1, "Этому агенту нужны ваши чаты Telegram, а их чтение не подключено. "
                                       "Подключить: вкладка «Доступы», «Подключить чаты Telegram».", snap)
            return
        if s.get("builtin"):  # агент без модели: всё делает сам Огонёк
            code, text = run_builtin_agent(s["builtin"], p, say, dry)
            say(text.splitlines()[0] if text else "готово")
            if code or dry or text.startswith("карточка"):  # пустые проверки каждые 5 минут журнал не засоряют
                audit("finish", ok=code == 0, runtime="без модели", **({"dry": True} if dry else {}))
            if dry:
                dry_report(name, s, code, text, snap)
            return
        sys.path.insert(0, str(CORE))
        import gate  # noqa: E402
        if name == "meeting-prep" and not dry:
            recorder_check(p)  # до проверки встречи: предупредить о записи нужно и тогда, когда готовить нечего
        if not force:
            go, why = gate.check(name, lambda *a: cmd_run(list(a), capture=True, timeout=300))
            if OFFLINE.search(why or ""):
                offline_alert(name, why, p)
            elif not dry:
                failures("связь", None)  # связь есть: следующий обрыв снова стоит сообщить
            if not go:
                say("пропуск: " + why)
                return
            if why:
                say(why)
        chain = [s["runtime"]]
        fb = p.get("fallback_runtime")
        if fb and fb.get("kind") and runtime_name(fb) != runtime_name(s["runtime"]):
            chain.append(fb)  # запасная модель: только если владелец сам выбрал её в настройке
        pol = get_policy()
        banned = [rt for rt in chain if not pol.model_allowed(rt)]
        chain = [rt for rt in chain if pol.model_allowed(rt)]
        if banned:
            say("политика: модель запрещена: " + ", ".join(runtime_name(rt) for rt in banned))
            audit("отказ", why="политика: модель запрещена", runtime=",".join(runtime_name(rt) for rt in banned))
        if not chain:
            text = (f"{p.get('assistant_name') or 'Огонёк'}: «{s['title']}» не запущен: выбранная модель запрещена политикой "
                    "компании. Выберите разрешённую модель в настройках Огонька.")
            if dry:
                dry_report(name, s, 1, text, snap)
            elif failures(name, ["policy"]):
                notify(text, p)
            return
        t_run = time.time()
        os.environ["BRIEF_RUN_T0"] = str(t_run)
        frequent = runs_soon(s["schedule"], 60)  # следующий запуск по расписанию скоро: он и будет повтором
        waits = [0] if force or frequent else [0, *RETRY_WAITS]
        who = p.get("assistant_name") or "Огонёк"
        code, answer, fails, dead, used, partial = 1, "", [], set(), None, False
        for n, wait in enumerate(waits):
            if wait:
                at = datetime.now() + timedelta(seconds=wait)
                if n == 1:
                    notify(f"{who}: «{s['title']}» задерживается: {reasons(fails)}. Повторю в {at:%H:%M}.", p)
                say(f"повтор в {at:%H:%M}")
                time.sleep(wait)
            for rt in chain:
                if runtime_name(rt) in dead:
                    continue
                t0 = time.time()
                masked = pol.mask_needed(rt)
                say(f"старт, модель: {rt.get('kind')} {rt.get('model', '')}".rstrip() + (", с обезличиванием" if masked else ""))
                audit("start", runtime=rt.get("kind"), model=rt.get("model", ""), **({"dry": True} if dry else {}),
                      **({"mask": True} if masked else {}))
                code, answer = run_masked(name, rt, files[name], p, log, say) if masked else \
                    run_model(rt, render(files[name], p), ws, log, p, say)
                if code == 0:
                    used = rt
                    break
                why = why_failed(answer)
                fails.append((rt, why))
                say(f"ошибка ({why[0]}): {(answer or '')[-300:]}")
                audit("finish", ok=False, why=why[0], runtime=rt.get("kind"))
                if not dry and sent_since(name, t0):  # сообщение уже ушло: повтор прислал бы его второй раз
                    say("сообщение владельцу уже ушло, повтор не нужен")
                    code, partial, used = 0, True, rt
                    break
                if why[0] in ("auth", "setup"):
                    dead.add(runtime_name(rt))  # без человека не починится: повторять незачем
            if code == 0 or len(dead) == len(chain):
                break
        (logdir / "последний.md").write_text(answer or "", encoding="utf-8")
        if not dry:
            governance.provenance(me, name, t_run, ws)  # какие файлы из каких источников: для отзыва доступа
        if dry:
            say("пробный прогон " + ("готов" if code == 0 else f"с ошибкой: {answer[-500:] if answer else code}"))
            audit("finish", ok=code == 0, dry=True)
            dry_report(name, s, code, answer if code == 0 or not fails else reasons(fails) + "\n\n" + (answer or ""), snap)
        elif code == 0:
            gate.commit(name)
            failures(name, None)
            say("готово" + (f" через запасную модель {runtime_name(used)}" if used is not chain[0] else "")
                + (", после ошибки модели" if partial else ""))
            audit("finish", ok=True, runtime=used.get("kind"))
        else:
            text = reasons(fails)
            say(f"не получилось: {text}")
            if s.get("fallback") == "digest":
                notify(digest(p, s, text), p, kind="сводка")
                say("отправлена сводка без модели")
            elif failures(name, sorted({w[0] for _, w in fails})):
                notify(f"{who}: «{s['title']}» не отработал: {text}."
                       + (" Попробую на следующем запуске." if frequent else ""), p)
    finally:
        os.environ.pop("BRIEF_RUN_T0", None)
        if dry:  # упал до отчёта: копию личных файлов всё равно убираем
            shutil.rmtree(Path(os.environ["BRIEF_DRY"]) / "Brief", ignore_errors=True)
        try:
            lock.rmdir()
        except OSError:
            pass


MEETING_CARD = "meeting-card.json"  # в STATE: по каким встречам карточка уже пришла


def md_to_tg(text):
    """Документ Огонька (заголовки «#», пункты «- ») в разметку бота: заголовки жирным, пункты с «• »."""
    import html as H
    out = []
    for line in text.splitlines():
        if line.startswith("#"):
            out.append(f"<b>{H.escape(line.lstrip('#').strip())}</b>")
        elif line.startswith("- "):
            out.append("• " + H.escape(line[2:]))
        else:
            out.append(H.escape(line))
    return "\n".join(out).strip()


def weekly_report_agent(p, say, dry=False):
    """weekly-report: черновик отчёта наверх за неделю в «Отчёты» и в бота. Пробный прогон только показывает текст."""
    ui, _ = core_ui()
    sh = board_sh()
    if dry:
        import decisions as D  # noqa: E402
        import report as R  # noqa: E402
        b = ui.board(sh)
        start, end = R.week_bounds(datetime.now().date())
        return 0, R.weekly(b, D.protocols(base_workspace(p), p.get("name", "")), start, end, b.get("unowned") or [], b.get("team") or [])
    r = ui.weekly_report(sh, 7)
    code = notify(md_to_tg(r["text"]) + f"\n\n<i>Черновик: {r['path']}. Поправьте и отправьте сами.</i>", p, kind="")
    say(f"отчёт: {r['path']}" + ("" if code == 0 else ", бот не ответил"))
    return 0, f"отчёт за неделю: {r['path']}"


def asks_agent(p, say, dry=False):
    """inbox-asks: просьбы к сроку от знакомых людей сами встают в «Я должен» (задача и реестр), в бота короткий список.
    Незнакомые отправители и одинаковые вопросы только сообщением: решает владелец в окне. Пробный прогон не ставит."""
    import html as H
    ui, _ = core_ui()
    sh = board_sh()
    ui.last_board(sh)
    r = ui.inbound(sh, wait=True)
    take = [a for a in r["asks"] if a["known"] and a["left"] >= -2]
    f = STATE / "asks-agent.json"
    try:
        told = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        told = {}
    new_same = [g for g in r["same"] if g["key"] not in told.get("same", {})]
    added = take if dry else [a for a in take if not ui.ask_take(sh, a).get("error")]
    if not added and not new_same:
        return 0, "новых просьб к сроку и повторяющихся вопросов нет"
    when = lambda a: f"{a['due'][8:10]}.{a['due'][5:7]}" + (f" {a['time']}" if a.get("time") else "")  # noqa: E731
    lines = []
    if added:
        lines += ["<b>Просят к сроку</b>"] + [f"• {H.escape(a['who'])}: {H.escape(a['title'])} · до {when(a)}"
                                             + (f" (письмо «{H.escape(a['subject'][:60])}»)" if a.get("subject") else " (Telegram)")
                                             for a in added]
        lines += ["Поставил в «Я должен», список «Из переписки»." if not dry else "Поставил бы в «Я должен»."]
    if new_same:
        lines += [""] * bool(lines) + ["<b>Спрашивают одно и то же</b>"] + [
            f"• «{H.escape(g['about'][:120])}»: " + ", ".join(H.escape(n) for n in dict.fromkeys(q["who"] for q in g["asked"]))
            for g in new_same] + ["Ответить всем или поручить: окно Огонька, «Входящие»."]
    text = "\n".join(lines)
    if dry:
        return 0, text
    told.setdefault("same", {}).update({g["key"]: datetime.now().date().isoformat() for g in new_same})
    old = (datetime.now().date() - timedelta(days=30)).isoformat()
    told["same"] = {k: v for k, v in told["same"].items() if v >= old}
    f.write_text(json.dumps(told, ensure_ascii=False), encoding="utf-8")
    code = notify(text, p, kind="")
    say(f"в «Я должен»: {len(added)}, одинаковых вопросов: {len(new_same)}" + ("" if code == 0 else ", бот не ответил"))
    return 0, f"просьб к сроку: {len(added)}, одинаковых вопросов: {len(new_same)}"


def run_builtin_agent(kind, p, say, dry=False):
    """Агенты без модели. meeting-card: за 3-8 минут до встречи карточка в бота: кто, что обещали друг другу,
    последнее письмо или сообщение, открытый вопрос. Пробный прогон собирает карточку ближайшей встречи и не шлёт."""
    if kind == "weekly-report":
        return weekly_report_agent(p, say, dry)
    if kind == "inbox-asks":
        return asks_agent(p, say, dry)
    if kind != "meeting-card":
        return 1, f"нет такого встроенного агента: {kind}"
    ui, focus = core_ui()
    sh = board_sh()
    stf = STATE / MEETING_CARD
    try:
        sent = json.loads(stf.read_text(encoding="utf-8")).get("sent", [])
    except (OSError, ValueError):
        sent = []
    if not dry:  # сначала дешёвый взгляд в календарь: доску и почту собираем, только когда встреча правда скоро
        cal = sh(["run", "calendar", "1"], 120)
        if cal.get("error"):
            return 1, f"календарь: {cal['error']}"
        now = datetime.now()
        near = [e for e in cal.get("events") or [] if not e.get("canceled") and not e.get("all_day")
                and f"{e.get('start', '')[:16]}|{e.get('title', '')}" not in sent
                and focus.L.parse_at(e.get("start")) and
                focus.CARD_FROM * 60 <= (focus.L.parse_at(e["start"]) - now).total_seconds() < focus.CARD_TO * 60]
        if not near:
            return 0, f"встреч через {focus.CARD_FROM}-{focus.CARD_TO} минут нет"
    b = ui.board(sh)
    if dry:
        ms = [m for m in focus.meets_today(b) if m.get("people") or m.get("links")][:1]
        if not ms:
            return 0, "Сегодня больше нет встреч с людьми: карточку собрать не по чему."
    else:
        ms = focus.soon(b, sent)
    out = []
    for m in ms:
        c = focus.gather(sh, b, m, ui.book())
        text = focus.text_of(c)
        if dry:
            out.append(focus.strip_html(text))
            continue
        code = notify(text, p, kind="")
        say(f"карточка «{m.get('title', '')}» {m['start'][11:16]}" + ("" if code == 0 else ": бот не ответил, показал на компьютере"))
        sent.append(focus.key(m))
        out.append(f"карточка: {m.get('title', '')} {m['start'][11:16]}")
    if not dry:
        stf.parent.mkdir(parents=True, exist_ok=True)
        stf.write_text(json.dumps({"sent": sent[-200:]}, ensure_ascii=False), encoding="utf-8")
    return 0, "\n\n".join(out) or f"встреч через {focus.CARD_FROM}-{focus.CARD_TO} минут нет"


# повтор через 20 минут и ещё через 40 (BRIEF_RETRY_WAITS только для тестов)
RETRY_WAITS = tuple(int(x) for x in os.environ.get("BRIEF_RETRY_WAITS", "1200,2400").split(",") if x)


def run_masked(name, rt, md, p, log, say):
    """Запуск модели на копии рабочей папки, где имена, адреса, телефоны и номера заменены метками.
    Команды brief run в этом запуске отдают ответы тоже с метками, а записи (задачи, черновики, бот) получают
    настоящие значения. Что модель записала в копии, переносится в настоящую папку с настоящими значениями."""
    sys.path.insert(0, str(CORE))
    import mask  # noqa: E402
    real = base_workspace(p)
    mdir = STATE / "masked" / name
    shutil.rmtree(mdir, ignore_errors=True)
    mdir.mkdir(parents=True, mode=0o700)
    global _MASKER
    _MASKER = None
    m = get_masker(p)
    snap = mask.mirror(real, mdir / "Brief", m)
    m.save()
    os.environ["BRIEF_MASK"] = str(mdir)
    try:
        prompt = m.mask(render(md, p))
        m.save()
        code, answer = run_model(rt, prompt, mdir / "Brief", log, p, say)
    finally:
        os.environ.pop("BRIEF_MASK", None)
        _MASKER = None
        m = get_masker(p)
        moved = mask.write_back(mdir / "Brief", real, m, snap)
        shutil.rmtree(mdir, ignore_errors=True)
    if moved:
        say("из копии с метками перенесено файлов: " + str(len(moved)))
    audit("обезличено", files=len(snap), back=len(moved))
    return code, m.unmask(answer or "")


def run_model(rt, prompt, ws, log, p, say):
    if rt.get("kind") == "codex":
        return run_codex(prompt, ws, log)
    if rt.get("kind") == "claude":
        return run_claude(prompt, ws, log, rt)
    if rt.get("kind") in ("openai", "ollama", "local"):
        sys.path.insert(0, str(CORE))
        import harness  # noqa: E402
        return harness.run(prompt, rt, p, ws, say, lambda a: cmd_run(a, capture=True, timeout=600), audit)
    return 1, f"неизвестная модель в профиле: {rt}"


def runtime_name(rt):
    k = (rt or {}).get("kind")
    return {"claude": "Claude", "codex": "ChatGPT"}.get(k) or (rt or {}).get("model") or "модель"


def runs_soon(cron, minutes):
    if not cron:
        return False
    sys.path.insert(0, str(CORE))
    import schedule  # noqa: E402
    now = datetime.now().replace(second=0, microsecond=0)
    return any(schedule.due(cron, now + timedelta(minutes=i)) for i in range(1, minutes + 1))


def why_failed(text):
    """Почему модель не отработала, простыми словами: (вид, подробность). Виды: limit, auth, setup, down, other."""
    t = text or ""
    low = t.lower()
    if OFFLINE.search(t):
        return "offline", ""
    # Без VPN Claude и ChatGPT отвечают отказом по стране; в тексте бывают 403 и слово про вход, но входить заново
    # не нужно, и модель нельзя вычёркивать из повтора: VPN часто поднимается через минуту после пробуждения
    if re.search(r"supported.countries|supported regions|unsupported (?:country|region)|"
                 r"not available in your (?:country|region)|unsupported_country", low):
        return "region", ""
    if re.search(r"не найден", low):
        return "setup", ""
    if re.search(r"usage limit|rate.?limit|limit reached|hit your limit|quota|\b429\b|лимит", low):
        when = ""
        m = re.search(r"limit reached\|(\d{10})", t)
        if m:
            when = "снова можно в " + datetime.fromtimestamp(int(m.group(1))).strftime("%H:%M")
        elif (m := re.search(r"resets? (?:at )?([0-9][0-9:]*\s*(?:am|pm)?)", low)):
            when = "сброс в " + m.group(1).strip()
        elif (m := re.search(r"try again in ([^.\n]+)", low)):
            when = "снова можно через " + re.sub(r"hours?", "ч", re.sub(r"minutes?", "мин", m.group(1))).strip()
        return "limit", when
    if re.search(r"log ?in|logged|unauthori[sz]ed|\b401\b|\b403\b|invalid api key|authenticat|войти|войдите|вход в", low):
        return "auth", ""
    if re.search(r"overloaded|\b5\d\d\b|connection|timed? ?out|network|unavailable|не ответил|не уложил|время", low):
        return "down", ""
    line = next((x.strip() for x in t.splitlines() if x.strip()), "")
    return "other", line[:150]


def reasons(fails):
    """Причины без повторов: «кончился лимит подписки Claude (сброс в 15:00); ChatGPT сейчас не отвечает»."""
    out = []
    for rt, (kind, detail) in fails:
        who = runtime_name(rt)
        text = {"limit": f"кончился лимит подписки {who}" + (f" ({detail})" if detail else ""),
                "auth": f"{who} просит войти заново: откройте Огонёк, шаг «Где думает помощник»",
                "setup": f"{who} не найден на компьютере: откройте Огонёк, шаг «Где думает помощник»",
                "down": f"{who} сейчас не отвечает",
                "region": f"{who} недоступен без VPN: включите VPN",
                "offline": "компьютер не выходит в интернет: проверьте Wi-Fi и VPN"}.get(kind, f"{who} вернул ошибку: {detail}")
        if text not in out:
            out.append(text)
    return "; ".join(out) or "модель не ответила"


def sent_since(agent, t0):
    """Агент успел отправить владельцу сообщение в бота после t0 (по журналу аудита)."""
    f = AUDIT / f"{datetime.now():%Y-%m-%d}.jsonl"
    if not f.exists():
        return False
    for x in f.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(x)
        except ValueError:
            continue
        if r.get("event") == "run" and r.get("agent") == agent and r.get("cap") == "tg" and r.get("code") == 0 \
                and (r.get("args") or [""])[0] == "notify" and datetime.fromisoformat(r["at"]).timestamp() >= t0 - 1:
            return True
    return False


def failures(agent, kinds):
    """Помнит последнюю неудачу агента, чтобы частые агенты (бот, встречи) не писали одно и то же каждые 15 минут.
    kinds=None: агент отработал, забыть. Возвращает True, если о неудаче стоит написать владельцу."""
    f = STATE / "failures.json"
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if kinds is None:
        if data.pop(agent, None) is not None:
            f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return False
    prev = data.get(agent) or {}
    tell = prev.get("kinds") != kinds or time.time() - prev.get("at", 0) > 6 * 3600
    if tell:
        data[agent] = {"kinds": kinds, "at": time.time()}
        STATE.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return tell


def digest(p, s, reason):
    """Сводка без модели, когда ни одна модель не ответила: встречи, задачи на сегодня, сколько писем и чатов ждёт.
    Без разбора и без текста писем, только то, что можно собрать кодом."""
    from html import escape
    today = datetime.now().date()

    def get(*a):
        cap = a[0]
        if cap not in (p.get("connectors") or {}) or not bound(cap, p):
            return None, None
        code, out = cmd_run(list(a), capture=True, timeout=600)
        try:
            d = json.loads(out)
        except ValueError:
            return None, "не прочиталось"
        return (None, "не прочиталось") if code or (isinstance(d, dict) and d.get("error")) else (d, None)

    who = p.get("assistant_name") or "Огонёк"
    lines = [f"<b>{escape(s['title'])} без разбора</b>",
             f"{escape(who)}: модель не ответила ({escape(reason)}). Ниже то, что собрано без неё.", ""]
    cal, err = get("calendar", "24")
    if cal is not None or err:
        lines.append("<b>Встречи сегодня</b>")
        evs = []
        for e in (cal or {}).get("events", []):
            try:
                st = datetime.fromisoformat(str(e.get("start", "")).replace("Z", "+00:00")).astimezone()
            except ValueError:
                continue
            if st.date() == today and not e.get("canceled"):
                evs.append(f"{st:%H:%M} {escape(e.get('title') or 'без названия')}")
        lines += evs or [err or "нет"]
        lines.append("")
    tasks, err = get("tasks", "list", "1")
    if tasks is not None or err:
        lines.append("<b>Задачи на сегодня</b>")
        parts = [tasks] if isinstance(tasks, dict) and "due" in tasks else \
            [v for v in (tasks or {}).values() if isinstance(v, dict)]
        items = []
        for part in parts:
            for t in part.get("due", []):
                if str(t.get("due", ""))[:10] <= today.isoformat():
                    late = f" (просрочена на {t['overdue_days']} дн.)" if t.get("overdue_days") else ""
                    items.append(f"- {escape(t.get('title') or '')}{late}")
        lines += items[:15] or [err or "нет"]
        lines.append("")
    mail, err = get("mail", "14", "100")
    if mail is not None or err:
        if isinstance(mail, list):
            unread = sum(1 for m in mail if not m.get("read"))
            flagged = sum(1 for m in mail if m.get("flagged"))
            lines.append(f"<b>Почта</b>: за ночь {len(mail)} писем, непрочитанных {unread}"
                         + (f", с флажком {flagged}" if flagged else ""))
        else:
            lines.append(f"<b>Почта</b>: {err}")
    tg, err = get("tg", "inbox", "16")
    if isinstance(tg, dict) and tg.get("not_connected"):
        lines.append("<b>Telegram</b>: чтение чатов не подключено")
    elif tg is not None or err:
        if isinstance(tg, dict):
            names = [escape(c.get("chat") or "") for c in tg.get("awaiting_reply", [])]
            lines.append("<b>Telegram</b>: " + (f"ждут ответа {', '.join(names[:10])}" if names else "ответа никто не ждёт")
                         + (f"; не открытых чатов {tg['unread_not_opened']}" if tg.get("unread_not_opened") else ""))
        else:
            lines.append(f"<b>Telegram</b>: {err}")
    return "\n".join(lines).strip()


DRY_SKIP = ("Журнал", ".tmp")


def dry_start(name, real):
    """Копия рабочей папки для пробного прогона: агент пишет протоколы и досье в неё, настоящие не трогает,
    иначе пробный протокол созвона пометил бы созвон обработанным."""
    d = STATE / "dry" / name
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(mode=0o700, parents=True)
    (STATE / "dry").chmod(0o700)
    big = lambda folder, names: [n for n in names if (Path(folder) / n).is_file()  # noqa: E731
                                 and (Path(folder) / n).stat().st_size > 5_000_000]
    if real.exists():
        shutil.copytree(real, d / "Brief", symlinks=True, ignore=lambda folder, names: [
            n for n in names if Path(folder) == real and n in DRY_SKIP] + big(folder, names))
    for sub in DRY_SKIP:
        (d / "Brief" / sub).mkdir(parents=True, exist_ok=True)
    os.environ["BRIEF_DRY"] = str(d)
    return d, {str(f.relative_to(d / "Brief")): f.stat().st_mtime for f in (d / "Brief").rglob("*") if f.is_file()}


def dry_report(name, s, code, answer, snap):
    """Отчёт пробного прогона: что пришло бы в бота, какие задачи и черновики появились бы, какие файлы записал.
    Копию папки после этого удаляем: второй экземпляр личных файлов не держим."""
    d = Path(os.environ["BRIEF_DRY"])
    acts = d / "действия.jsonl"
    actions = [json.loads(x) for x in acts.read_text(encoding="utf-8").splitlines() if x.strip()] if acts.exists() else []
    root, files = d / "Brief", []
    for f in sorted(root.rglob("*")):
        rel = f.relative_to(root)
        if not f.is_file() or rel.parts[0] in DRY_SKIP or f.name.startswith("."):
            continue
        if str(rel) not in snap or f.stat().st_mtime > snap[str(rel)]:
            text = f.read_text(encoding="utf-8", errors="replace")[:8000] if f.suffix in (".md", ".txt") else ""
            files.append({"path": str(rel), "new": str(rel) not in snap, "text": text})
    rep = {"agent": name, "title": s["title"], "at": datetime.now().isoformat(timespec="seconds"), "ok": code == 0,
           "answer": (answer or "")[-6000:], "actions": actions, "files": files}
    (d / "отчёт.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    acts.unlink(missing_ok=True)
    shutil.rmtree(root, ignore_errors=True)
    return rep


def dry_last(name):
    f = STATE / "dry" / name / "отчёт.json"
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


CODEX_OFF = ["shell_tool", "computer_use", "in_app_browser", "browser_use", "browser_use_external",
             "image_generation", "apps", "plugins"]


def service_lines(text):
    """В журнал агента только служебные строки (ошибки, вызовы инструментов), без текста писем и ответов модели."""
    keep = re.compile(r"^(mcp:|error|ERROR|warning|WARN|Error|Traceback|\s*File \"|[A-Za-z]+Error:)")
    return "".join(x + "\n" for x in text.splitlines() if keep.match(x))[-4000:]


def run_codex(prompt, ws, log):
    """Подписка ChatGPT через Codex без окна. Командной строки, интернета, браузера и плагинов у Codex нет:
    читать, писать и звать коннекторы он может только инструментами brief (core/mcp_brief.py), внутри рабочей
    папки и с записью в журнал аудита. Свой config.toml пользователя не подключается."""
    codex = codex_bin()
    if not codex:
        return 1, "не найден Codex: обновите ChatGPT или запустите установку снова"
    hint = ("Работай только инструментами сервера brief: brief (команды из задания, то, что стоит после `run`), "
            "read_file, write_file, list_files. Других инструментов нет. Файлы только внутри рабочей папки, "
            "временные в .tmp/. Команды почты, голосовых и созвонов отвечают до 10 минут.\n")
    out = ws / "Журнал" / ".codex-last.md"
    out.unlink(missing_ok=True)
    agent = os.environ.get("BRIEF_AGENT", "codex")
    q = lambda v: json.dumps(str(v), ensure_ascii=False)  # noqa: E731  строка TOML
    mcp_env = "{" + ", ".join(f"{k}={q(v)}" for k, v in (("BRIEF_HOME", HOME), ("PATH", os.environ.get("PATH", "")),
                                                            ("LANG", "ru_RU.UTF-8"))
                                     + tuple((k, os.environ[k]) for k in ("BRIEF_DRY", "BRIEF_MASK", "BRIEF_RUN_T0")
                                             if os.environ.get(k))) + "}"
    cmd = [codex, "exec", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--ignore-rules",
           "-s", "workspace-write", *[x for o in CODEX_OFF for x in ("--disable", o)],
           "-c", 'web_search="disabled"', "-c", 'approval_policy="never"', "-c", 'model_reasoning_effort="medium"',
           "-c", "sandbox_workspace_write.network_access=false",
           "-c", f"mcp_servers.brief.command={q(sys.executable)}",
           "-c", "mcp_servers.brief.args=[" + ", ".join(q(x) for x in ("-I", CORE / "mcp_brief.py", agent, ws)) + "]",
           "-c", f"mcp_servers.brief.env={mcp_env}",
           "-c", "mcp_servers.brief.tool_timeout_sec=900", "-c", 'mcp_servers.brief.default_tools_approval_mode="approve"',
           "-C", str(ws), "-o", str(out), "-"]
    try:
        r = subprocess.run(cmd, input=hint + prompt, text=True, capture_output=True, timeout=2400)
        rc, err = r.returncode, r.stdout + r.stderr
    except subprocess.TimeoutExpired:
        rc, err = 124, "error: Codex не уложился в 40 минут"
    with open(log, "a", encoding="utf-8") as lf:
        lf.write(service_lines(err))
    answer = out.read_text(encoding="utf-8") if out.exists() else ""
    out.unlink(missing_ok=True)
    return rc, answer or service_lines(err)[-1000:]


def claude_status():
    """Claude Code и вход по подписке Claude (Pro, Max): тот же аккаунт, что и чат claude.ai."""
    exe = claude_bin()
    if not exe:
        return {"found": False}
    try:
        r = subprocess.run([exe, "auth", "status", "--json"], capture_output=True, text=True, timeout=60)
        st = json.loads(r.stdout or "{}")
    except (subprocess.TimeoutExpired, ValueError):
        st = {}
    return {"found": True, "path": exe, "logged_in": bool(st.get("loggedIn")),
            "method": st.get("authMethod", ""), "plan": st.get("subscriptionType") or ""}


def run_claude(prompt, ws, log, rt):
    """Подписка Claude через Claude Code без окна. Свои настройки, навыки, хуки и MCP пользователя не подключаются
    (--safe-mode); инструменты: только `brief run …` и файлы внутри рабочей папки; интернета нет."""
    exe = claude_bin()
    if not exe:
        return 1, "не найден Claude Code: откройте настройку (brief setup) и войдите в Claude"
    hint = ("Команды `brief run …` для почты, голосовых и созвонов работают до 10 минут: ставь таймаут "
            "команды 600000 мс и дожидайся результата, не запускай их повторно параллельно. Вызывай `brief run …` "
            "отдельной командой, без конвейеров и `&&`: другие команды запрещены. Файлы читай и пиши только "
            "внутри рабочей папки; временные файлы клади в .tmp.\n")
    area = claude_area(ws)  # настоящий путь: Claude сверяет правила по нему
    allowed = [f"Bash(brief run *)", f"Read({area})", f"Edit({area})", "Glob", "Grep"]
    env = dict(os.environ, PATH=f"{HOME / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}")
    if PLATFORM == "windows":
        bash = git_bash()
        if not bash:
            return 1, "Claude Code на Windows работает через Git: запустите установку Огонька снова, она поставит Git"
        env["CLAUDE_CODE_GIT_BASH_PATH"] = bash
    env.pop("ANTHROPIC_API_KEY", None)  # только подписка: случайный ключ API из окружения не должен списывать деньги
    with open(log, "a", encoding="utf-8") as lf:
        try:
            r = subprocess.run([exe, "-p", "--safe-mode", "--no-session-persistence",
                                "--model", rt.get("model") or "sonnet",
                                "--tools", "Bash,Read,Write,Edit,Glob,Grep",
                                "--allowedTools", *allowed,
                                "--permission-mode", "dontAsk", "--permission-prompts", "none",
                                "--output-format", "text"],
                               input=hint + prompt, text=True, capture_output=True, cwd=str(ws), env=env,
                               timeout=int(rt.get("time_limit", 2400)))
        except subprocess.TimeoutExpired:
            lf.write("Claude: превышено время\n")
            return 124, "Claude не уложился в отведённое время"
        lf.write(service_lines(r.stderr))
    if r.returncode:  # причина (лимит, вход, сбой) бывает и в stdout, и в stderr
        return r.returncode, (r.stdout.strip() + "\n" + r.stderr.strip()[-1500:]).strip() or "Claude не ответил"
    return 0, r.stdout.strip() or "Claude не ответил"


def cmd_agents(_args):
    p = load_profile()
    for name, md in agent_files(p).items():
        s = agent_settings(name, md, p)
        rt = s["runtime"]
        print(f"{'вкл ' if s['on'] else 'выкл'}  {name:<18} {s['title']:<26} {s['schedule']:<16} "
              f"{rt.get('kind')}{' ' + rt['model'] if rt.get('model') else ''}  ({s['source']})")


def cmd_connectors(_args):
    p = load_profile()
    used = {cid for _, cid in bound_pairs(p)}
    for cid, c in connectors().items():
        if PLATFORM not in c.get("platforms", [PLATFORM]):
            continue
        print(f"\n{'[подключено] ' if cid in used else ''}{c.get('title', cid)}  ({cid})")
        print(f"  Зачем: {c.get('purpose', '')}")
        for x in c.get("can", []):
            print(f"  Может: {x}")
        for x in c.get("cannot", []):
            print(f"  Не может: {x}")
        print(f"  Данные: {c.get('data', '')}")


def cmd_profile(args):
    p = load_profile()
    if not args:
        print(json.dumps(p, ensure_ascii=False, indent=2))
        return
    if len(args) == 1:
        print(json.dumps(p.get(args[0]), ensure_ascii=False))
        return
    key, val = args[0], " ".join(args[1:])
    try:
        val = json.loads(val)
    except ValueError:
        pass
    p[key] = val
    save_profile(p)
    print(f"{key} сохранено")


def model_row(rt, label):
    if rt.get("kind") == "codex":
        codex = codex_bin()
        ok = bool(codex) and subprocess.run([codex, "login", "status"], capture_output=True).returncode == 0
        return (f"{label}: Codex (ChatGPT)", ok, "", "войдите: codex login")
    if rt.get("kind") == "claude":
        st = claude_status()
        return (f"{label}: подписка Claude", st.get("logged_in", False), st.get("plan", ""),
                "откройте brief setup и войдите в Claude" if st.get("found") else "откройте brief setup: поставлю Claude Code")
    sys.path.insert(0, str(CORE))
    import harness  # noqa: E402
    ok, detail = harness.ping(rt)
    return (f"{label}: {rt.get('model', '')}", ok, detail, "запустите программу с моделью (Ollama, LM Studio)")


def cmd_doctor(_args):
    p = load_profile()
    rows = [("Имя", bool(p.get("name")), p.get("name", ""), "brief profile name <Имя>")]
    ws = workspace(p)
    rows.append(("Папка", ws.exists(), str(ws), "запустите установку"))
    rows.append(model_row(p.get("runtime") or {"kind": "codex"}, "Модель"))
    if (p.get("fallback_runtime") or {}).get("kind"):
        rows.append(model_row(p["fallback_runtime"], "Запасная модель"))
    for cap, cid in bound_pairs(p):
        spec = connectors().get(cid, {})
        chk = spec.get("check")
        if not chk or chk[0] != cap:
            continue
        try:
            code, out, err = run_one(cap, cid, chk[1:], p, 180)
            out = out if out.strip() else err[-500:]
        except LookupError as e:
            code, out = 1, json.dumps({"error": str(e)}, ensure_ascii=False)
        try:
            d = json.loads(out)
            err = d.get("error")
        except (ValueError, AttributeError):
            d, err = {}, None if code == 0 else out[:120]
        if code == 0 and isinstance(d.get("rows"), list):  # коннектор проверяет части отдельно (Telegram: бот и чтение)
            rows += [(r.get("name", cid), "off" if r.get("off") else bool(r.get("ok")), str(r.get("detail") or "")[:120],
                      str(r.get("fix") or "")[:160]) for r in d["rows"]]
            continue
        rows.append((spec.get("title", cid), code == 0 and not err, str(err or "")[:120], spec.get("setup", "")[:160]))
    rows += access_rows(p)
    pol = get_policy()
    disk = gov().disk_encryption()
    if disk != "не проверено":
        rows.append(("Шифрование диска", "включён" in disk, disk if "включён" in disk else "",
                     disk if "включён" not in disk else ""))
    if pol.active:
        rows.append(("Политика компании", not pol.error, pol.summary(), "сообщите администратору: файл политики испорчен"))
        for rt in [p.get("runtime") or {"kind": "codex"}] + ([p["fallback_runtime"]] if (p.get("fallback_runtime") or {}).get("kind") else []):
            if not pol.model_allowed(rt):
                rows.append((f"Модель {runtime_name(rt)}", False, "запрещена политикой", "выберите разрешённую модель"))
            elif pol.mask_needed(rt):
                rows.append((f"Модель {runtime_name(rt)}", "off", "данные уходят с метками вместо имён и адресов", ""))
        for cap, cid in bound_pairs(p):
            if not pol.source_allowed(cap, cid):
                rows.append((connectors().get(cid, {}).get("title", cid), False, "запрещён политикой: не используется",
                             f"brief revoke {cid}"))
    for name, ok, detail, fix in rows:  # ok == "off": выключено по выбору владельца, не ошибка
        print(f"{'выкл' if ok == 'off' else 'ок ' if ok else 'НЕТ'}  {name}{('  ' + detail) if detail else ''}")
        if ok == "off" and fix:
            print(f"     Если нужно: {fix}")
        elif not ok and fix:
            print(f"     Что сделать: {fix}")


def schedule_owner():
    """Чьё задание расписания стоит в системе: путь программы в нём, или None, если задания нет."""
    if PLATFORM == "windows":
        sys.path.insert(0, str(CORE))
        import schedule  # noqa: E402
        return schedule.owner_windows()
    import plistlib
    f = Path.home() / "Library/LaunchAgents/local.brief.plist"
    try:
        return (plistlib.loads(f.read_bytes()).get("ProgramArguments") or [""])[0]
    except (OSError, ValueError):
        return None


def schedule_mine():
    """Задание принадлежит этой установке (её ~/.brief): вторая установка или тест не трогают чужое расписание."""
    owner = schedule_owner()
    if owner is None:
        return True
    mine = ROOT if PLATFORM == "windows" else HOME  # на Windows в задании путь к brief.py этой установки
    return bool(owner) and Path(owner).resolve().is_relative_to(mine.resolve())


def cmd_schedule(args):
    sys.path.insert(0, str(CORE))
    import schedule  # noqa: E402
    if (args[0] if args else "list") in ("install", "remove") and not schedule_mine():
        sys.exit(f"Расписание на этом Mac ставила другая установка Огонька ({schedule_owner()}), не трогаю его. "
                 "Выключите его там или удалите ту установку.")
    p = load_profile()
    jobs = {n: agent_settings(n, f, p) for n, f in agent_files(p).items()}
    if PLATFORM == "windows":
        if HOME.resolve() != (Path.home() / ".brief").resolve() and (args[:1] or ["list"])[0] == "install":
            sys.exit("Расписание Windows ставится только для основной установки (~/.brief)")
        res = schedule.apply_windows(args[0] if args else "list", jobs, venv_python(windowless=True),
                                     CORE / "brief.py", STATE)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return
    app = HOME / "helpers" / "Огонёк.app" / "Contents" / "MacOS" / "ogonyok"
    res = schedule.apply(args[0] if args else "list", jobs, HOME / "bin" / "brief", workspace(p) / "Журнал", app)
    print(json.dumps(res, ensure_ascii=False, indent=2))


CATCH_UP = 6 * 3600  # пропущенное, пока Mac спал, догоняем не дальше чем за 6 часов


WAKE_SETTLE = 120  # после пробуждения Wi-Fi и VPN поднимаются минуту-две: раньше модель отвечает отказом по стране
WAKE_MAX = 300  # дольше пяти минут после пробуждения не ждём: дальше сбой разберёт повтор агента


def last_wake():
    """Когда компьютер последний раз проснулся или включился (секунды эпохи); None, если узнать нельзя.
    BRIEF_WAKE_AT задаёт это время вручную (тесты)."""
    if os.environ.get("BRIEF_WAKE_AT"):
        return float(os.environ["BRIEF_WAKE_AT"])
    if PLATFORM != "mac":
        return None
    times = []
    for key in ("kern.waketime", "kern.boottime"):
        try:
            out = subprocess.run(["sysctl", "-n", key], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            continue
        if (m := re.search(r"sec = (\d+)", out)) and int(m.group(1)) > 0:
            times.append(int(m.group(1)))
    return max(times) if times else None


def model_host(rt):
    """Куда стучится модель: по этому адресу проверяем, что связь после пробуждения поднялась."""
    from urllib.parse import urlparse
    k = (rt or {}).get("kind")
    if k == "claude":
        return "api.anthropic.com", 443
    if k == "codex":
        return "chatgpt.com", 443
    u = urlparse((rt or {}).get("base_url") or "")
    return (u.hostname, u.port or (443 if u.scheme == "https" else 80)) if u.hostname else None


def reachable(addr, timeout=5):
    import socket
    try:
        socket.create_connection(addr, timeout=timeout).close()
        return True
    except OSError:
        return False


def settle_after_wake(p, now=time.time, sleep=time.sleep):
    """Агенты, которым пора, не стартуют в первую минуту после пробуждения: ждём WAKE_SETTLE секунд и связи
    с сервером модели, но не дольше WAKE_MAX после пробуждения. Возвращает, сколько секунд ждали."""
    woke = last_wake()
    if not woke or now() - woke >= WAKE_MAX:
        return 0
    t0 = now()
    if (rest := woke + WAKE_SETTLE - now()) > 0:
        sleep(rest)
    addr = model_host(p.get("runtime"))
    while addr and now() < woke + WAKE_MAX and not reachable(addr):
        sleep(10)
    return round(now() - t0)


def cmd_tick(_args):
    """Будит launchd: запустить агентов, которым пора с прошлого тика. Каждый агент в своём процессе:
    долгий утренний брифинг не задерживает ответы бота."""
    sys.path.insert(0, str(CORE))
    import schedule  # noqa: E402
    p = load_profile()
    st = HOME / "state" / "tick.json"
    st.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now().replace(second=0, microsecond=0)
    try:
        last = datetime.fromisoformat(json.loads(st.read_text(encoding="utf-8"))["last"])
    except (OSError, ValueError, KeyError):
        last = now - timedelta(minutes=1)
    last = max(last, now - timedelta(seconds=CATCH_UP))
    minutes = [last + timedelta(minutes=i) for i in range(1, int((now - last).total_seconds() // 60) + 1)]
    st.write_text(json.dumps({"last": now.isoformat()}), encoding="utf-8")
    due = []
    for name, f in agent_files(p).items():
        s = agent_settings(name, f, p)
        if s["on"] and s["schedule"] and any(schedule.due(s["schedule"], m) for m in minutes):
            due.append(name)
    if not due:
        return
    waited = settle_after_wake(p)  # tick.json уже записан: следующий tick не запустит тех же агентов второй раз
    (workspace(p) / "Журнал").mkdir(parents=True, exist_ok=True)
    for name in due:
        log = open(workspace(p) / "Журнал" / "launchd.log", "a", encoding="utf-8")
        spawn(brief_argv() + ["agent", name], log)
    print(f"[{now:%Y-%m-%d %H:%M}] запущены: {', '.join(due)}" + (f" (ждали связь после пробуждения {waited} с)"
                                                                   if waited else ""))


REPO = "Muzharov-D/brief"  # открытый репозиторий: обновление без git и без входа в GitHub


def update_archive():
    """Установка без git (скачана архивом): берём последнюю версию с GitHub архивом и кладём поверх кода.
    Настройки и файлы пользователя лежат в ~/.brief и ~/Brief и не трогаются."""
    import tarfile
    import tempfile
    import urllib.request
    ver = ROOT / ".version"
    try:
        with urllib.request.urlopen(f"https://api.github.com/repos/{REPO}/commits/main", timeout=30) as r:
            sha = json.load(r)["sha"]
    except (OSError, ValueError, KeyError) as e:
        sys.exit(f"Обновление не скачалось: {e}")
    if ver.exists() and ver.read_text().strip() == sha:
        print("Уже последняя версия.")
        return False
    old_news = set((ROOT / "ЧТО-НОВОГО.md").read_text(encoding="utf-8").splitlines()) \
        if (ROOT / "ЧТО-НОВОГО.md").exists() else set()
    with tempfile.TemporaryDirectory() as tmp:
        arc = Path(tmp) / "brief.tar.gz"
        try:
            urllib.request.urlretrieve(f"https://codeload.github.com/{REPO}/tar.gz/{sha}", arc)
            with tarfile.open(arc) as t:
                t.extractall(tmp, filter="data")
        except (OSError, tarfile.TarError) as e:
            sys.exit(f"Обновление не скачалось: {e}")
        new = next(p for p in Path(tmp).iterdir() if p.is_dir())
        keep = {str(f.relative_to(new)) for f in new.rglob("*")}
        for f in sorted(ROOT.rglob("*"), reverse=True):  # файлы, которых в новой версии нет
            rel = str(f.relative_to(ROOT))
            if rel not in keep and rel != ".version" and not rel.startswith("."):
                f.unlink() if f.is_file() or f.is_symlink() else shutil.rmtree(f, ignore_errors=True)
        shutil.copytree(new, ROOT, dirs_exist_ok=True)
    ver.write_text(sha + "\n")
    news = [x for x in (ROOT / "ЧТО-НОВОГО.md").read_text(encoding="utf-8").splitlines()
            if x.startswith("- ") and x not in old_news]
    print("Обновлено. Что нового:\n" + ("\n".join(news) or "мелкие исправления"))
    return True


def cmd_update(_args):
    if not (ROOT / ".git").exists():
        if update_archive():
            after_update()
        return
    before = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    r = subprocess.run(["git", "-C", str(ROOT), "pull", "--ff-only"], capture_output=True, text=True)
    if r.returncode:
        sys.exit("Обновление не скачалось: " + (r.stderr or r.stdout).strip()[:300])
    after = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    if before == after:
        print("Уже последняя версия.")
        deps_sync()  # код мог прийти не через brief update (git pull, слияние): помощники и библиотеки сверяем всё равно
        if PLATFORM == "mac":
            sync_helpers()
        return
    log = subprocess.run(["git", "-C", str(ROOT), "diff", before, after, "--", "ЧТО-НОВОГО.md"],
                         capture_output=True, text=True).stdout
    news = [x[1:] for x in log.splitlines() if x.startswith("+") and not x.startswith("+++")]
    print("Обновлено. Что нового:\n" + ("\n".join(news) or "мелкие исправления"))
    after_update()


def deps_sync():
    """Библиотеки по закреплённому списку (requirements-*.txt): обновление ядра без них оставило бы старые
    или сломанные версии (так 25.11 голосовые перестали расшифровываться). Ставим, только если список изменился."""
    import hashlib
    req = ROOT / f"requirements-{'windows' if PLATFORM == 'windows' else 'mac'}.txt"
    py = venv_python()
    if not req.exists() or not (HOME / "venv").exists():  # без своего окружения в системный Python не ставим
        return
    mark = STATE / "requirements.sha"
    h = hashlib.sha256(req.read_bytes()).hexdigest()
    if mark.exists() and mark.read_text().strip() == h:
        return
    uv = shutil.which("uv") or str(Path.home() / ".local/bin" / ("uv.exe" if PLATFORM == "windows" else "uv"))
    if not Path(uv).exists():
        print("Библиотеки не обновлены: нет uv. Запустите установщик ещё раз.")
        return
    r = subprocess.run([uv, "pip", "install", "-q", "--python", py, "-r", str(req)], capture_output=True, text=True)
    if r.returncode:
        print("Библиотеки не обновились: " + (r.stderr or r.stdout).strip()[-300:])
        return
    STATE.mkdir(parents=True, exist_ok=True)
    mark.write_text(h)
    print("Библиотеки обновлены по списку " + req.name)


def after_update():
    deps_sync()
    if PLATFORM == "windows":
        if schedule_owner() is not None and schedule_mine():
            cmd_schedule(["install"])  # путь к Python или к коду мог измениться: переставляем своё задание
        return
    if PLATFORM == "mac":
        sync_helpers()
        la = Path.home() / "Library/LaunchAgents"
        mine = schedule_owner() is not None and schedule_mine()
        if mine or list(la.glob("local.brief.*.plist")):
            cmd_schedule(["install"])  # расписание этой установки было включено: переставляем; чужое и выключенное не трогаем


def sync_helpers():
    """Новые или изменённые помощники из обновления: копия в ~/.brief/helpers и подпись на этом Mac.
    Неизменённые не трогаем. Подпись без сертификата повторяемая: тот же файл даёт ту же подпись, разрешения macOS сохраняются."""
    import hashlib
    dst_dir = HOME / "helpers"
    dst_dir.mkdir(parents=True, exist_ok=True)

    def digest(app):
        exe = app / "Contents" / "MacOS"
        return hashlib.sha256(b"".join(x.read_bytes() for x in sorted(exe.glob("*")) if x.is_file())).hexdigest() \
            if exe.exists() else ""
    known_f = HOME / "state" / "helpers.json"  # подпись меняет файл, поэтому сравниваем с исходником прошлой установки
    try:
        known = json.loads(known_f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        known = {}
    for app in sorted((ROOT / "helpers").glob("*.app")):
        dst = dst_dir / app.name
        src = digest(app)
        if dst.exists() and known.get(app.name) == src:
            continue
        known[app.name] = src
        subprocess.run(["rm", "-rf", str(dst)])
        ok = subprocess.run(["ditto", "--noextattr", str(app), str(dst)]).returncode == 0 and \
            subprocess.run(["xattr", "-cr", str(dst)]).returncode == 0 and \
            subprocess.run(["codesign", "--force", "-s", "-", str(dst)], capture_output=True).returncode == 0
        print(f"{'обновлён' if ok else 'НЕ подписался'} помощник {app.stem}")
        if ok and app.name == "Огонёк.app":
            known.pop("в Программах", None)
    main = HOME.resolve() == (Path.home() / ".brief").resolve()  # тест или вторая установка Программы не трогают
    if PLATFORM == "mac" and main and (dst_dir / "Огонёк.app").exists() and not known.get("в Программах"):
        # копия в ~/Applications: Огонёк находится через Spotlight и Dock. Ставим при установке и после обновления;
        # если человек её удалил, а приложение не менялось, не возвращаем
        apps = Path.home() / "Applications"
        apps.mkdir(exist_ok=True)
        subprocess.run(["rm", "-rf", str(apps / "Огонёк.app")])
        known["в Программах"] = subprocess.run(["ditto", str(dst_dir / "Огонёк.app"), str(apps / "Огонёк.app")]).returncode == 0
    known_f.parent.mkdir(parents=True, exist_ok=True)
    known_f.write_text(json.dumps(known, ensure_ascii=False), encoding="utf-8")


def cmd_setup(args):
    sys.path.insert(0, str(CORE))
    import wizard  # noqa: E402
    wizard.main(args)


# Что macOS разрешает отдельно приложению Огонёк, от имени которого идёт расписание.
# Из Терминала или мастера всё работает, а в фоне macOS ждёт ответа на окно «Огонёк хочет управлять Почтой»:
# ночью его никто не видит, и чтение почты падает через 2 минуты (так было 23.11 с вечерним разбором).
def as_list(v):
    return v if isinstance(v, list) else ([v] if v else [])


BG_ACCESS = {"mail": ("apple-mail", ["1", "5"], "Почта")}
ACCESS_FILE = STATE / "доступ-в-фоне.json"


def access_kind(code, out):
    """ok, denied (запрещено в Настройках), no_answer (окно осталось без ответа) или error."""
    if code == 0:
        return "ok"
    if "-1743" in out or "not authorized" in out.lower() or "не разрешено" in out.lower():
        return "denied"
    if "-1712" in out or code == 124:
        return "no_answer"
    return "error"


def cmd_access(args):
    """brief access: при настройке, пока человек за компьютером, вызвать запросы macOS от имени Огонёк.app.
    Окно «Разрешить» появляется сейчас, а не в 8 утра, когда брифинг работает в фоне."""
    p = load_profile()
    todo = {cap: v for cap, v in BG_ACCESS.items() if v[0] in as_list(p.get("connectors", {}).get(cap))}
    if args[:1] == ["inner"]:  # уже внутри Огонёк.app: обращаемся к приложениям, macOS спрашивает от его имени
        os.environ["BRIEF_ACTOR"] = "проверка доступа в фоне"
        res = {}
        for cap, (_cid, cargs, title) in todo.items():
            code, out = cmd_run([cap, *cargs], capture=True, timeout=150)
            res[cap] = {"title": title, "status": access_kind(code, out)}
        print(json.dumps(res, ensure_ascii=False))
        return
    app = HOME / "helpers" / "Огонёк.app"
    if PLATFORM != "mac" or not todo or not app.exists():
        res = {}
    else:
        f = STATE / f"access-{os.getpid()}.json"
        STATE.mkdir(parents=True, exist_ok=True)
        try:  # через open: тогда для macOS это запуск Огонька, а не дочерний процесс Терминала
            subprocess.run(["open", "-W", "-n", "-g", "--stdout", str(f), "--stderr", "/dev/null", "-a", str(app),
                            "--args", "access", "inner"], timeout=400, capture_output=True)
            res = json.loads(f.read_text(encoding="utf-8").strip().splitlines()[-1])
        except (subprocess.TimeoutExpired, OSError, ValueError, IndexError):
            res = {cap: {"title": v[2], "status": "error"} for cap, v in todo.items()}
        finally:
            f.unlink(missing_ok=True)
        res = {k: dict(v, at=datetime.now().isoformat(timespec="seconds")) for k, v in res.items()}
        ACCESS_FILE.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False))


def access_rows(p):
    """Для brief doctor: что Огоньку разрешено в фоне по последней проверке."""
    try:
        last = json.loads(ACCESS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        last = {}
    fix = ("Системные настройки, Конфиденциальность и безопасность, Автоматизация: у Огонька включите {t}. "
           "Или запустите brief access и нажмите «Разрешить».")
    rows = []
    for cap, (cid, _a, title) in BG_ACCESS.items():
        if PLATFORM != "mac" or cid not in as_list(p.get("connectors", {}).get(cap)):
            continue
        st = (last.get(cap) or {}).get("status")
        detail = {"ok": "", None: "не проверено: brief access", "denied": "запрещено",
                  "no_answer": "окно macOS осталось без ответа"}.get(st, "ошибка проверки")
        rows.append((f"{title} в фоне", st == "ok", detail, fix.format(t=title)))
    return rows


def cmd_app(args):
    sys.path.insert(0, str(CORE))
    import box  # noqa: E402
    if (args[:1] and args[0] in ("setup", "sync", "install")) and not get_policy().notify_allowed("miniapp"):
        audit("отказ", cap="app", args=args[:1], why="политика: мини-приложение выключено")
        sys.exit("Мини-приложение выключено политикой компании: данные дня в Telegram не отправляются.")
    box.main(args)


def cmd_uninstall(args):
    """brief uninstall [да]: убрать программу Огонька с компьютера. Данные владельца (рабочая папка, журнал,
    настройки, справочник людей) не трогаем: говорим, где они лежат, удаляет их человек сам."""
    p = load_profile()
    main = HOME.resolve() == (Path.home() / ".brief").resolve()  # тест или вторая установка систему не трогают
    parts = [HOME / "venv", HOME / "helpers", HOME / "bin"]
    if PLATFORM == "mac" and main:
        parts.append(Path.home() / "Applications" / "Огонёк.app")
    if args[:1] != ["да"]:
        print("Будет сделано:")
        print("  выключено расписание агентов и обновление мини-приложения;")
        for x in parts:
            if x.exists():
                print(f"  в Корзину: {x}")
        print("Останутся (это ваши данные, удалите сами, если нужно):")
        print(f"  рабочая папка {base_workspace(p)}; настройки, журнал и ключи {HOME}; программа {ROOT}")
        print("Чтобы удалить: brief uninstall да")
        return
    os.environ.setdefault("BRIEF_ACTOR", "человек")
    done = []
    if schedule_owner() is not None and schedule_mine():
        try:
            cmd_schedule(["remove"])
            done.append("расписание выключено")
        except SystemExit:
            pass
    if PLATFORM == "mac" and main:
        sys.path.insert(0, str(CORE))
        import box  # noqa: E402
        box.install(remove=True)
        done.append("обновление мини-приложения выключено")
    trash = Path.home() / (".Trash" if PLATFORM == "mac" else "Огонёк-удалено")
    trash.mkdir(parents=True, exist_ok=True)
    for x in parts:
        if x.exists():
            dst = trash / f"{x.name}-огонёк-{datetime.now():%H%M%S}"
            shutil.move(str(x), str(dst))
            done.append(f"в Корзине: {x.name}")
    audit("удаление", parts=done)
    print("Огонёк удалён: " + "; ".join(done) + ".")
    print(f"Ваши данные остались: {base_workspace(p)}, {HOME}. Код программы: {ROOT}, папку можно удалить.")


def gov():
    sys.path.insert(0, str(CORE))
    import governance  # noqa: E402
    return governance


def cmd_revoke(args):
    """brief revoke <источник>: отозвать доступ к источнику (коннектор или возможность) и убрать его данные."""
    if not args:
        sys.exit("brief revoke <источник>: например brief revoke telegram или brief revoke mail")
    os.environ.setdefault("BRIEF_ACTOR", "человек")
    e = gov().revoke(sys.modules[__name__], args[0], load_profile())
    if e.get("error"):
        sys.exit(e["error"])
    print(f"Доступ к «{args[0]}» отозван. Отключено: {', '.join(e['unbound']) or 'не было подключено'}.")
    print(f"Файлов убрано из рабочей папки: {e['files']}" + (f" (архив: {e['archive']})" if e["archive"] else ""))
    print(f"Обязательств больше не используется: {len(e['commitments'])}; признаков людей стёрто: {e['people_ids']}.")


def cmd_report(args):
    """brief report [дней]: метрики пилота в Отчёты/метрики-ДАТА.md."""
    days = int(args[0]) if args and args[0].isdigit() else 7
    m = gov().report(sys.modules[__name__], days, load_profile())
    print(json.dumps(m, ensure_ascii=False, indent=1))


def cmd_policy(_args):
    """brief policy: действующая политика компании и описание для службы безопасности в Отчёты/Для ИБ.md."""
    pol = get_policy()
    print(pol.summary())
    f = gov().write_security(sys.modules[__name__], load_profile())
    print(f"Описание для службы безопасности: {f}")


def cmd_support(_args):
    """brief support: архив для поддержки в Загрузки, без писем, сообщений и протоколов."""
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            cmd_doctor([])
        except SystemExit:
            pass
    f = gov().support(sys.modules[__name__], load_profile(), buf.getvalue())
    print(f"Архив для поддержки: {f}")
    print("В нём проверка, настройки без ключей, политика и журнал действий без содержимого писем и сообщений.")


COMMANDS = {"app": cmd_app, "setup": cmd_setup, "run": cmd_run, "agent": cmd_agent, "agents": cmd_agents, "connectors": cmd_connectors,
            "profile": cmd_profile, "audit": cmd_audit, "doctor": cmd_doctor, "schedule": cmd_schedule, "tick": cmd_tick,
            "update": cmd_update, "access": cmd_access, "alert": cmd_alert, "revoke": cmd_revoke, "report": cmd_report,
            "policy": cmd_policy, "support": cmd_support, "uninstall": cmd_uninstall}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(__doc__)
        sys.exit(0 if len(sys.argv) < 2 else 1)
    COMMANDS[sys.argv[1]](sys.argv[2:])
