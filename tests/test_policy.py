# -*- coding: utf-8 -*-
"""Политика компании, подтверждения, обезличивание, отзыв доступа, отчёты: копия ядра, поддельный источник,
поддельная модель. Запуск: python3 -m unittest discover -s tests"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# Поддельная почта: list отдаёт два письма, send пишет присланный файл рядом (так видно, что ушло наружу)
FAKE = r'''
import json, sys
from pathlib import Path
here = Path(__file__).parent
if sys.argv[1] == "list":
    print(json.dumps({"items": [
        {"from": "Анна Смирнова <a.smirnova@corp.ru>", "text": "Анна Смирнова просит оплатить картой 4276 1234 5678 9012, тел. +7 911 123-45-67"},
        {"from": "hr@corp.ru", "text": "Строго конфиденциально: зарплаты"}]}, ensure_ascii=False))
elif sys.argv[1] == "send":
    with open(here / "sent.txt", "a", encoding="utf-8") as f:
        f.write(Path(sys.argv[2]).read_text(encoding="utf-8") + "\n")
    print(json.dumps({"ok": True}))
'''


def call(name, args, i):
    return {"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}


class Model(BaseHTTPRequestHandler):
    """Поддельная модель: следующий шаг строится из того, что она увидела (метки берутся из ответов)."""
    seen = []
    steps = None

    def log_message(self, *a):
        pass

    def do_GET(self):
        self._send({"data": [{"id": "fake-model"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Model.seen.append(body)
        tools = [m.get("content") or "" for m in body["messages"] if m["role"] == "tool"]
        step = Model.steps(len(Model.seen) - 1, tools)
        msg = {"role": "assistant", "content": step} if isinstance(step, str) else \
            {"role": "assistant", "content": "", "tool_calls": [call(step[0], step[1], len(Model.seen))]}
        self._send({"choices": [{"message": msg}]})

    def _send(self, d):
        data = json.dumps(d, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class PolicyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = self.tmp / "repo"
        shutil.copytree(REPO, self.repo, ignore=shutil.ignore_patterns(".git", "design", "tests", "helpers"))
        d = self.repo / "connectors/fakemail"
        d.mkdir()
        (d / "connector.json").write_text(json.dumps({
            "id": "fakemail", "title": "Почта (тест)", "provides": {"mail": "m.py"}, "writes": {"mail": ["send"]},
            "check": ["mail", "list"], "usage": {"mail": "mail list | send <файл>"}, "purpose": "", "can": [],
            "cannot": [], "data": ""}), encoding="utf-8")
        (d / "m.py").write_text(FAKE, encoding="utf-8")
        self.sent = d / "sent.txt"
        self.home = self.tmp / "home"
        self.ws = self.tmp / "ws"
        (self.ws / "Люди").mkdir(parents=True)
        (self.ws / "Агенты").mkdir()
        (self.ws / "Люди/Анна Смирнова.md").write_text(
            "# Анна Смирнова\nКомпания и роль: финансовый директор\nКонтакты: a.smirnova@corp.ru\n", encoding="utf-8")
        (self.ws / "Контекст.md").write_text("Главный партнёр: Анна Смирнова, a.smirnova@corp.ru.\n", encoding="utf-8")
        (self.ws / "Агенты/тест.md").write_text("---\ntitle: Тест\n---\nСделай тест для {ИМЯ}.\n", encoding="utf-8")
        self.policy = self.tmp / "policy.json"
        self.srv = HTTPServer(("127.0.0.1", 0), Model)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        Model.seen = []
        Model.steps = lambda n, tools: "Готово."
        self.alerts = self.tmp / "alerts.txt"
        self.env = dict(os.environ, BRIEF_HOME=str(self.home), BRIEF_POLICY=str(self.policy), HOME=str(self.tmp / "user"),
                        BRIEF_ALERT_FILE=str(self.alerts), BRIEF_RETRY_WAITS="")
        for k in ("BRIEF_AGENT", "BRIEF_DRY", "BRIEF_MASK"):
            self.env.pop(k, None)
        self.brief("profile", "name", "Сергей Иванов")
        self.brief("profile", "workspace", str(self.ws))
        self.brief("profile", "connectors", json.dumps({"mail": "fakemail"}))
        self.brief("profile", "runtime", json.dumps({"kind": "openai", "model": "fake-model",
                                                     "base_url": f"http://127.0.0.1:{self.srv.server_port}/v1"}))

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(self.tmp)

    def set_policy(self, **kw):
        self.policy.write_text(json.dumps(kw, ensure_ascii=False), encoding="utf-8")

    def brief(self, *args, **env):
        return subprocess.run([sys.executable, "-I", str(self.repo / "core/brief.py"), *args], capture_output=True,
                              text=True, env=dict(self.env, **env), timeout=120)

    def run_json(self, *args, code=0, **env):
        r = self.brief("run", *args, **env)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def audit(self):
        rows = []
        for f in (self.home / "audit").glob("*.jsonl"):
            rows += [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()]
        return rows

    def note(self, name, data):
        f = self.ws / ".tmp" / name
        f.parent.mkdir(exist_ok=True)
        f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return str(f)

    # ---------------------------------------------------------------- источники и скрытие

    def test_no_policy_is_personal_mode(self):
        self.assertEqual(len(self.run_json("mail", "list")["items"]), 2)
        self.run_json("mail", "send", self.note("m.txt", "текст"), BRIEF_AGENT="x")
        self.assertTrue(self.sent.exists())

    def test_hide_and_deny_source(self):
        self.set_policy(data={"hide": ["строго конфиденциально"]})
        out = self.run_json("mail", "list")
        self.assertEqual(len(out["items"]), 1)
        self.assertEqual(out["скрыто_политикой"], 1)
        self.assertNotIn("зарплаты", json.dumps(out, ensure_ascii=False))
        self.assertEqual(self.audit()[-1]["hidden"], 1)

        self.set_policy(sources={"deny": ["fakemail"]})
        out = self.run_json("mail", "list", code=1)
        self.assertTrue(out["запрещено_политикой"])
        self.set_policy(sources={"allow": ["calendar"]})          # не в списке разрешённых
        self.run_json("mail", "list", code=1)

    def test_broken_policy_closes_actions(self):
        self.policy.write_text("{не json", encoding="utf-8")
        out = self.run_json("mail", "send", self.note("m.txt", "текст"), code=1, BRIEF_AGENT="x")
        self.assertTrue(out["запрещено_политикой"])
        self.assertFalse(self.sent.exists())
        r = self.brief("doctor")
        self.assertIn("не читается", r.stdout)

    # ---------------------------------------------------------------- действия и подтверждения

    def test_action_deny(self):
        self.set_policy(actions={"mail send": "deny"})
        out = self.run_json("mail", "send", self.note("m.txt", "текст"), code=1, BRIEF_AGENT="x")
        self.assertIn("запрещено политикой", out["error"])
        self.assertFalse(self.sent.exists())
        self.assertEqual(self.audit()[-1]["event"], "отказ")

    def test_confirm_only_by_owner(self):
        self.set_policy(actions={"default": "confirm"})
        f = self.note("m.json", {"items": [{"title": "Счёт для Смирновой"}]})
        out = self.run_json("mail", "send", f, BRIEF_AGENT="bot-inbox")
        self.assertEqual(out["ждёт_подтверждения"], 1)
        self.assertIn("Счёт для Смирновой", out["что"])
        self.assertFalse(self.sent.exists())
        Path(f).write_text("подменённое", encoding="utf-8")       # после постановки в очередь файл менять бесполезно

        out = self.run_json("approvals", "confirm", "1", code=1, BRIEF_AGENT="bot-inbox")
        self.assertIn("не писал", out["error"])                 # агент сам подтвердить не может
        state = self.home / "state"
        (state / "voice-recent.json").write_text(json.dumps(
            [{"t": time.time(), "text": "подтверди 1", "forwarded": True}]), encoding="utf-8")
        self.run_json("approvals", "confirm", "1", code=1, BRIEF_AGENT="bot-inbox")   # пересланное не считается
        (state / "voice-recent.json").write_text(json.dumps([{"t": time.time(), "text": "Подтверди 1, пожалуйста"}]),
                                                 encoding="utf-8")
        out = self.run_json("approvals", "confirm", "1", BRIEF_AGENT="bot-inbox")
        self.assertEqual(out["status"], "выполнено")
        self.assertIn("Счёт для Смирновой", self.sent.read_text(encoding="utf-8"))
        self.assertNotIn("подменённое", self.sent.read_text(encoding="utf-8"))
        self.run_json("approvals", "confirm", "1", code=1)       # второй раз не выполняется
        sys.path.insert(0, str(self.repo / "core"))
        try:
            import governance
            self.assertEqual(governance.digits("Подтверди четыре"), "Подтверди 4")   # голосовое словами
        finally:
            sys.path.remove(str(self.repo / "core"))
            sys.modules.pop("governance", None)

        self.run_json("mail", "send", self.note("m2.txt", "второе"), BRIEF_AGENT="x")
        self.assertEqual([x["n"] for x in self.run_json("approvals", "list")["ждут"]], [2])
        self.assertEqual(self.run_json("approvals", "reject", "2")["status"], "отменено")   # человек в терминале
        self.assertNotIn("второе", self.sent.read_text(encoding="utf-8"))
        events = [r["event"] for r in self.audit()]
        self.assertIn("ждёт_подтверждения", events)
        self.assertIn("подтверждено", events)
        self.assertIn("отклонено", events)

    def test_voice_memos_remembered(self):
        (self.repo / "connectors/fakevoice").mkdir()
        (self.repo / "connectors/fakevoice/connector.json").write_text(json.dumps(
            {"id": "fakevoice", "title": "Голос", "provides": {"voice": "v.py"}, "purpose": "", "can": [], "cannot": [],
             "data": ""}), encoding="utf-8")
        (self.repo / "connectors/fakevoice/v.py").write_text(
            "import json\nprint(json.dumps({'memos': [{'source': 'бот, текст', 'text': 'подтверди 3', 'key': 'k1'},"
            "{'source': 'бот, текст, переслано от Ивана', 'text': 'подтверди 4', 'key': 'k2'}]}, ensure_ascii=False))\n",
            encoding="utf-8")
        self.brief("profile", "connectors", json.dumps({"mail": "fakemail", "voice": "fakevoice"}))
        self.run_json("voice", "1", BRIEF_AGENT="bot-inbox")
        rows = json.loads((self.home / "state/voice-recent.json").read_text(encoding="utf-8"))
        self.assertEqual([(r["text"], r.get("forwarded", False)) for r in rows], [("подтверди 3", False), ("подтверди 4", True)])

    # ---------------------------------------------------------------- модели

    def test_model_denied(self):
        self.set_policy(models={"allow": ["ollama", "local"]})
        r = self.brief("agent", "тест", "force")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(Model.seen, [])
        self.assertIn("запрещена политикой", self.alerts.read_text(encoding="utf-8"))
        r = self.brief("doctor")
        self.assertIn("запрещена политикой", r.stdout)

    def test_internal_model_not_masked(self):
        self.set_policy(models={"mask": "external", "internal": [f"http://127.0.0.1:{self.srv.server_port}/"]})
        self.brief("agent", "тест", "force")
        self.assertIn("Сергей Иванов", Model.seen[0]["messages"][1]["content"])   # 127.0.0.1 и так локальный
        self.brief("profile", "runtime", json.dumps({"kind": "openai", "model": "fake-model",
                                                     "base_url": "https://llm.other.example/v1"}))
        sys.path.insert(0, str(self.repo / "core"))
        import policy as pol_mod
        pol = pol_mod.Policy(self.home)
        os.environ["BRIEF_POLICY"] = str(self.policy)
        try:
            pol = pol_mod.Policy(self.home)
            self.assertTrue(pol.mask_needed({"kind": "openai", "base_url": "https://llm.other.example/v1"}))
            self.assertTrue(pol.mask_needed({"kind": "claude"}))
            self.assertFalse(pol.mask_needed({"kind": "ollama"}))
        finally:
            os.environ.pop("BRIEF_POLICY")
            sys.path.remove(str(self.repo / "core"))

    # ---------------------------------------------------------------- обезличивание

    def test_mask_round_trip(self):
        self.set_policy(models={"mask": "always"}, mask={"words": ["Проект Север"]})
        (self.ws / "Контекст.md").write_text("Главный партнёр: Анна Смирнова, a.smirnova@corp.ru. Проект Север.\n",
                                             encoding="utf-8")
        seen = {}

        def steps(n, tools):
            if n == 0:
                return ("brief", {"command": "run mail list"})
            if n == 1:
                seen["mail"] = tools[-1]
                return ("read_file", {"path": "Контекст.md"})
            if n == 2:
                seen["ctx"] = tools[-1]
                seen["tok"] = re.search(r"\[Ч\d+\]", tools[0]).group(0)
                seen["mailtok"] = re.search(r"\[почта\d+\]", tools[0]).group(0)
                return ("write_file", {"path": ".tmp/out.txt", "content": f"Письмо для {seen['tok']} {seen['mailtok']}"})
            if n == 3:
                return ("brief", {"command": "run mail send .tmp/out.txt"})
            if n == 4:
                return ("write_file", {"path": "Брифинги/итог.md", "content": f"Встреча с {seen['tok']}"})
            return f"Готово: {seen['tok']}"

        Model.steps = steps
        r = self.brief("agent", "тест", "force")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        prompt = Model.seen[0]["messages"][1]["content"]
        self.assertNotIn("Сергей Иванов", prompt)                    # владелец тоже под меткой
        self.assertIn("метками", prompt)
        for text in (seen["mail"], seen["ctx"]):
            for real in ("Смирнова", "a.smirnova", "4276", "911", "Проект Север"):
                self.assertNotIn(real, text)
        self.assertIn("[номер", seen["mail"])
        self.assertIn("[тел", seen["mail"])
        self.assertIn("[скрыто", seen["ctx"])
        self.assertEqual(self.sent.read_text(encoding="utf-8").strip(), "Письмо для Анны Смирновой a.smirnova@corp.ru")
        self.assertEqual((self.ws / "Брифинги/итог.md").read_text(encoding="utf-8"), "Встреча с Анной Смирновой")
        self.assertEqual((self.ws / "Журнал/тест/последний.md").read_text(encoding="utf-8"), "Готово: Анна Смирнова")
        self.assertIn("a.smirnova@corp.ru", (self.ws / "Контекст.md").read_text(encoding="utf-8"))   # не испорчен
        vault = self.home / "data/mask.json"
        self.assertEqual(oct(vault.stat().st_mode & 0o777), "0o600")
        self.assertFalse((self.home / "state/masked/тест").exists())  # копия с метками убрана
        self.assertTrue(any(r.get("masked") for r in self.audit()))

    def test_dry_run_with_mask(self):
        self.set_policy(models={"mask": "always"})
        tok = {}

        def steps(n, tools):
            if n == 0:
                return ("brief", {"command": "run mail list"})
            if n == 1:
                tok["t"] = re.search(r"\[Ч\d+\]", tools[0]).group(0)
                return ("write_file", {"path": ".tmp/o.txt", "content": f"Для {tok['t']}"})
            if n == 2:
                return ("brief", {"command": "run mail send .tmp/o.txt"})
            if n == 3:
                return ("write_file", {"path": "Брифинги/пробно.md", "content": f"Встреча с {tok['t']}"})
            return "Готово."

        Model.steps = steps
        r = self.brief("agent", "тест", "dry")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(self.sent.exists())                                  # пробно: ничего не ушло
        self.assertFalse((self.ws / "Брифинги/пробно.md").exists())           # и настоящая папка не тронута
        acts = (self.home / "state/dry/тест/действия.jsonl")
        report = acts.read_text(encoding="utf-8") if acts.exists() else \
            (self.home / "state/dry/тест/отчёт.json").read_text(encoding="utf-8")
        self.assertIn("Анной Смирновой", report)                              # в отчёте настоящие имена

    def test_unmask_case(self):
        sys.path.insert(0, str(self.repo / "core"))
        try:
            import declension as D
            import mask
            for name, c, exp in [("Сергей Лабутин", "р", "Сергея Лабутина"), ("Евгений Котович", "т", "Евгением Котовичем"),
                                 ("Елена Губанова", "р", "Елены Губановой"), ("Анастасия Подскочина", "д", "Анастасии Подскочиной"),
                                 ("Павел Легирус", "р", "Павла Легируса"), ("Ирина Котович", "р", "Ирины Котович"),
                                 ("Сидорова Анна Петровна", "р", "Сидоровой Анны Петровны"), ("Лев Толстой", "т", "Львом Толстым"),
                                 ("Илья Ильин", "т", "Ильёй Ильиным"), ("Ольга Белых", "р", "Ольги Белых"),
                                 ("Сергей Шарга", "р", "Сергея Шарги"), ("Muzharov Dmitriy", "р", "Muzharov Dmitriy")]:
                self.assertEqual(D.inflect(name, c), exp)
            v = self.tmp / "vc.json"
            v.write_text(json.dumps({"tokens": {"[Ч1]": "Сергей Лабутин", "[Ч2]": "Елена Губанова", "[почта1]": "a@x.ru"}},
                                    ensure_ascii=False), encoding="utf-8")
            m = mask.Masker(v)
            self.assertEqual(m.unmask("Проверить у [Ч1]: смета; встреча с [Ч2|т]; [Ч1] обещал"),
                             "Проверить у Сергея Лабутина: смета; встреча с Еленой Губановой; Сергей Лабутин обещал")
            self.assertEqual(m.unmask("написать [Ч2|д] на [почта1]"), "написать Елене Губановой на a@x.ru")
            self.assertEqual(m.unmask("от [Ч1] и [Ч2]"), "от Сергея Лабутина и Елены Губановой")
            self.assertEqual(m.unmask("[Ч9|р] неизвестна"), "[Ч9|р] неизвестна")
            # уменьшительное перед фамилией уходит под метку целиком, глагол перед фамилией остаётся
            m.learn(json.dumps({"from": "Павел Легирус <p@x.ru>"}, ensure_ascii=False))
            self.assertEqual(m.unmask(m.mask("у Паши Легируса контакт")), "у Павла Легируса контакт")
            self.assertTrue(m.mask("Напомнить Легирусу").startswith("Напомнить [Ч"))
            self.assertNotIn("Паш", m.mask("Паша Легирус: контакт площадки"))
        finally:
            sys.path.pop(0)

    def test_mask_unit(self):
        sys.path.insert(0, str(self.repo / "core"))
        try:
            import people
            import mask
            book = people.Book(self.ws, "Сергей Иванов")
            m = mask.Masker(self.tmp / "v.json", book)
            s = m.mask("Встретился со Смирновой Анной и Анной Смирновой, пишите anna@x.ru, СНИЛС 123-456-789 01, ИНН 7701234567")
            self.assertNotIn("Смирнов", s)
            self.assertNotIn("anna@x.ru", s)
            self.assertNotIn("123-456", s)
            self.assertNotIn("7701234567", s)
            self.assertEqual(len(set(re.findall(r"\[Ч\d+\]", s))), 1)  # один человек, одна метка
            self.assertIn("anna@x.ru", m.unmask(s))
            self.assertEqual(m.mask("Сумма 1 250 000 руб, 15.11.2026"), "Сумма 1 250 000 руб, 15.11.2026")

            # люди, которых нет в справочнике: из полей «от кого», «участники»
            out = json.dumps({"from": "2026-11-01", "items": [
                {"from": "Пётр Котов <p.kotov@x.ru>", "text": "Котов обещал, Пётр Котов подтвердил"},
                {"from": "Anna Smirnova <a@corp.ru>", "text": "Anna Smirnova пишет"},
                {"attendees": ["Labutin Sergey (принял)"], "title": "Созвон с Labutin Sergey"}]}, ensure_ascii=False)
            self.assertEqual(m.learn(out), 3)
            s2 = m.mask(out)
            for real in ("Котов", "Labutin", "Anna Smirnova"):
                self.assertNotIn(real, s2)
            tok_anna = re.search(r"\[Ч\d+\]", m.mask("Анна Смирнова")).group(0)
            self.assertIn(tok_anna + " пишет", s2)              # латиницей тот же человек, та же метка
            self.assertIn("2026-11-01", s2)                      # дата в поле from не имя
            m.save()
            m2 = mask.Masker(self.tmp / "v.json", None)          # следующий запуск помнит выученные имена
            self.assertNotIn("Котов", m2.mask("Встреча с Петром Котовым"))
            self.assertNotIn("Петр", m2.mask("Встреча с Петром Котовым"))   # е вместо ё
        finally:
            sys.path.remove(str(self.repo / "core"))
            for k in ("people", "mask"):
                sys.modules.pop(k, None)

    # ---------------------------------------------------------------- отзыв

    def test_revoke_by_owner(self):
        Model.steps = lambda n, tools: [("brief", {"command": "run mail list"}),
                                        ("write_file", {"path": "Брифинги/из-почты.md", "content": "письмо Смирновой"})][n] \
            if n < 2 else "Готово."
        self.brief("agent", "тест", "force")
        prov = json.loads((self.home / "state/provenance.json").read_text(encoding="utf-8"))
        self.assertEqual(prov["Брифинги/из-почты.md"]["sources"], ["fakemail"])
        (self.ws / "Брифинги/своё.md").write_text("моё", encoding="utf-8")     # владелец написал сам

        t0 = time.time() - 1
        self.run_json("mail", "list", BRIEF_AGENT="after-call")
        add = self.run_json("commitments", "add", self.note("c.json", {"items": [
            {"key": "m1", "what": "Оплатить счёт", "to": "Анна Смирнова", "source": {"kind": "mail"}}]}),
            BRIEF_AGENT="after-call", BRIEF_RUN_T0=str(t0))
        reg = json.loads((self.ws / "Обязательства/реестр.json").read_text(encoding="utf-8"))
        self.assertEqual(reg["items"][0]["via"], ["fakemail"])

        r = self.brief("revoke", "mail")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.ws / "Брифинги/из-почты.md").exists())
        self.assertTrue((self.ws / "Брифинги/своё.md").exists())
        arch = list((self.home / "state/отозвано").glob("*-mail/Брифинги/из-почты.md"))
        self.assertEqual(len(arch), 1)                                         # не удалено, в архиве
        reg = json.loads((self.ws / "Обязательства/реестр.json").read_text(encoding="utf-8"))
        self.assertEqual(reg["items"][0]["status"], "revoked")
        out = self.run_json("commitments", "for", "Анна Смирнова")
        self.assertEqual(out["мы_обещали"], [])
        prof = json.loads((self.home / "profile.json").read_text(encoding="utf-8"))
        self.assertNotIn("mail", prof.get("connectors", {}))
        self.assertIn("отзыв", [x["event"] for x in self.audit()])
        self.assertTrue(add["items"][0]["added"])

    def test_revoke_by_policy_change(self):
        Model.steps = lambda n, tools: [("brief", {"command": "run mail list"}),
                                        ("write_file", {"path": "Брифинги/из-почты.md", "content": "x"})][n] \
            if n < 2 else "Готово."
        self.brief("agent", "тест", "force")
        self.assertTrue((self.ws / "Брифинги/из-почты.md").exists())
        self.set_policy(sources={"deny": ["mail"]})
        Model.steps = lambda n, tools: "Готово."
        self.brief("agent", "тест", "force")
        self.assertFalse((self.ws / "Брифинги/из-почты.md").exists())
        self.assertIn("отозван политикой", self.alerts.read_text(encoding="utf-8"))
        before = len(list((self.home / "state/отозвано").iterdir()))
        self.brief("agent", "тест", "force")                                   # второй раз не отзывается
        self.assertEqual(len(list((self.home / "state/отозвано").iterdir())), before)

    # ---------------------------------------------------------------- отчёты

    def test_report_policy_support(self):
        self.set_policy(organization="Тест", actions={"draft": "confirm"}, models={"mask": "external"},
                        data={"hide": ["конфиденциально"]})
        self.brief("agent", "тест", "force")
        self.run_json("mail", "list")
        (self.ws / "Отчёты").mkdir(exist_ok=True)
        (self.ws / "Отчёты/пропущено.md").write_text(f"- {date.today():%d.%m} прислать смету\n- 01.01.2020 старое\n",
                                                    encoding="utf-8")
        self.run_json("commitments", "add", self.note("c.json", {"items": [{"key": "k", "what": "Счёт"}]}))
        r = self.brief("report", "7")
        self.assertEqual(r.returncode, 0, r.stderr)
        m = json.loads(r.stdout)
        self.assertEqual(m["политика"]["скрыто_записей"], 1)
        self.assertEqual(m["полнота_поручений"], "50% (найдено 1, пропущено 1)")
        self.assertEqual(m["агенты"]["тест"]["успешно"], 1)
        self.assertTrue((self.ws / f"Отчёты/метрики-{date.today():%Y-%m-%d}.md").exists())

        r = self.brief("policy")
        self.assertEqual(r.returncode, 0, r.stderr)
        sec = (self.ws / "Отчёты/Для ИБ.md").read_text(encoding="utf-8")
        for words in ("Тест", "Модели", "без обезличивания", "Почта (тест)", "конфиденциально", "Журнал действий"):
            self.assertIn(words, sec)
        self.assertIn("Пределы политики", sec)
        self.assertIn("НЕ системная", sec)                     # политика из переменной: честно сказано
        self.assertIn("не полное обезличивание", sec)
        self.brief("profile", "runtime", json.dumps({"kind": "claude"}))
        self.brief("policy")
        sec = (self.ws / "Отчёты/Для ИБ.md").read_text(encoding="utf-8")
        self.assertIn("личная подписка", sec)

        r = self.brief("support")
        self.assertEqual(r.returncode, 0, r.stderr)
        z = next((self.tmp / "user/Downloads").glob("Огонёк-поддержка-*.zip"))
        with zipfile.ZipFile(z) as zf:
            body = "\n".join(zf.read(n).decode("utf-8") for n in zf.namelist())
            self.assertIn("журнал-действий.jsonl", zf.namelist())
        for secret in ("Смирнова", "a.smirnova", "4276", "Сергей Иванов"):
            self.assertNotIn(secret, body)

    def test_uninstall_keeps_data(self):
        (self.home / "venv/bin").mkdir(parents=True)
        (self.home / "helpers").mkdir()
        r = self.brief("uninstall")
        self.assertIn("brief uninstall да", r.stdout)
        self.assertTrue((self.home / "venv").exists())                        # без «да» ничего не делает
        r = self.brief("uninstall", "да")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.home / "venv").exists())
        self.assertTrue(list((self.tmp / "user/.Trash").glob("venv-огонёк-*")))   # в Корзине, не стёрто
        self.assertTrue((self.ws / "Контекст.md").exists())
        self.assertTrue((self.home / "profile.json").exists())

    def test_system_policy_wins_over_env(self):
        sys.path.insert(0, str(self.repo / "core"))
        try:
            import policy as pm
            sysf = self.tmp / "system-policy.json"
            sysf.write_text(json.dumps({"organization": "Компания", "models": {"allow": ["ollama"]}}), encoding="utf-8")
            self.set_policy(organization="Своя")                  # сотрудник подложил свою через BRIEF_POLICY
            old, os.environ["BRIEF_POLICY"] = os.environ.get("BRIEF_POLICY"), str(self.policy)
            orig = pm.system_path
            pm.system_path = lambda: sysf
            try:
                pol = pm.Policy(self.home)
                self.assertEqual(pol.organization, "Компания")
                self.assertTrue(pol.managed)
                self.assertFalse(pol.model_allowed({"kind": "claude"}))
                sysf.unlink()
                self.assertEqual(pm.Policy(self.home).organization, "Своя")   # без системной: пилот по переменной
                self.assertFalse(pm.Policy(self.home).managed)
            finally:
                pm.system_path = orig
                os.environ.pop("BRIEF_POLICY") if old is None else os.environ.__setitem__("BRIEF_POLICY", old)
        finally:
            sys.path.remove(str(self.repo / "core"))
            sys.modules.pop("policy", None)

    def test_audit_has_no_search_words(self):
        self.run_json("mail", "list", "Смирнова", "a.smirnova@corp.ru", "73")
        row = self.audit()[-1]
        self.assertEqual(row["args"][0], "list")
        self.assertEqual(row["args"][-1], "73")
        self.assertNotIn("Смирнова", json.dumps(row, ensure_ascii=False))
        self.assertNotIn("a.smirnova", json.dumps(row, ensure_ascii=False))

    def test_miniapp_off(self):
        self.set_policy(notify={"miniapp": False})
        r = self.brief("app", "sync")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("выключено политикой", r.stderr)


if __name__ == "__main__":
    unittest.main()
