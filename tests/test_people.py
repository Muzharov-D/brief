# -*- coding: utf-8 -*-
"""Справочник людей и реестр обязательств через brief run, с поддельной системой задач.
Запуск: python3 -m unittest discover -s tests"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# Поддельная система задач: состояние в файле tasks.json рядом, формат как у Напоминаний
FAKE_TASKS = r'''
import json, sys
from pathlib import Path
st = json.loads((Path(__file__).parent / "tasks.json").read_text(encoding="utf-8"))
cmd = sys.argv[1]
if cmd == "list":
    print(json.dumps({"today": "", "due": [t for t in st["open"] if t.get("due")],
                      "agent_lists_undated": [t for t in st["open"] if not t.get("due")], "open_by_list": {}},
                     ensure_ascii=False))
elif cmd == "done":
    print(json.dumps({"from": "", "completed": st["done"]}, ensure_ascii=False))
else:
    print(json.dumps({"error": "нет команды"}))
'''


class PeopleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = self.tmp / "repo"
        shutil.copytree(REPO, self.repo, ignore=shutil.ignore_patterns(".git", "design", "tests"))
        d = self.repo / "connectors/faketasks"
        d.mkdir()
        (d / "connector.json").write_text(json.dumps({
            "id": "faketasks", "title": "Задачи (тест)", "provides": {"tasks": "t.py"}, "check": ["tasks", "list", "1"],
            "usage": {"tasks": "tasks list | done"}, "purpose": "", "can": [], "cannot": [], "data": ""}), encoding="utf-8")
        (d / "t.py").write_text(FAKE_TASKS, encoding="utf-8")
        self.tasks = d / "tasks.json"
        self.set_tasks([], [])
        self.home = self.tmp / "home"
        self.ws = self.tmp / "ws"
        (self.ws / "Люди").mkdir(parents=True)
        (self.ws / ".tmp").mkdir()
        (self.ws / "Люди/Анна Смирнова.md").write_text(
            "# Анна Смирнова\nКомпания и роль: финансовый директор\nКонтакты: a.smirnova@corp.ru, Telegram @anna_sm\n",
            encoding="utf-8")
        (self.ws / "Люди/Анна Петрова.md").write_text("# Анна Петрова\nКомпания и роль: юрист\n", encoding="utf-8")
        self.env = dict(os.environ, BRIEF_HOME=str(self.home))
        self.env.pop("BRIEF_AGENT", None)
        self.env.pop("BRIEF_DRY", None)
        self.brief("profile", "name", "Сергей Иванов")
        self.brief("profile", "workspace", str(self.ws))
        self.brief("profile", "connectors", json.dumps({"tasks": "faketasks"}))

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def set_tasks(self, open_, done):
        self.tasks.write_text(json.dumps({"open": open_, "done": done}, ensure_ascii=False), encoding="utf-8")

    def brief(self, *args):
        return subprocess.run([sys.executable, "-I", str(self.repo / "core/brief.py"), *args], capture_output=True,
                              text=True, env=self.env, timeout=120)

    def run_json(self, *args, code=0):
        r = self.brief("run", *args)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def file(self, name, data):
        f = self.ws / ".tmp" / name
        f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return str(f)

    def test_people_across_sources(self):
        res = self.run_json("people", "resolve", self.file("o.json", {"items": [
            {"name": "Anna Smirnova", "email": "A.Smirnova@corp.ru", "source": "mail"},   # латиница, тот же адрес
            {"name": "Смирнова Анна", "bitrix_id": "21", "source": "bitrix"},              # порядок слов другой
            {"name": "Анна", "tg_username": "@anna_p", "source": "tg"},                   # подходят две Анны
            {"name": "Кирилл Воронов", "email": "k.voronov@x.ru", "source": "calendar"},  # новый
            {"name": "Speaker 2", "source": "call"}]}))["items"]
        self.assertEqual([r["match"] for r in res], ["точно", "по имени", "неясно", "новый", "нет"])
        self.assertEqual(res[0]["person"], "anna-smirnova")
        self.assertEqual(res[1]["person"], "anna-smirnova")
        self.assertEqual(len(res[2]["candidates"]), 2)
        card = self.run_json("people", "find", "21")["items"][0]
        self.assertEqual(card["id"], "anna-smirnova")       # номер Битрикс24 привязан
        self.assertEqual(card["role"], "финансовый директор")
        self.assertIn("anna_sm", card["tg_usernames"])      # из досье

        q = self.run_json("people", "questions")["items"]
        self.assertEqual(len(q), 1)
        self.assertIn("люди 1", q[0]["text"])
        self.run_json("people", "answer", "1", "x", code=1)
        a = self.run_json("people", "answer", "1", "1")    # первый вариант по алфавиту: Анна Петрова
        self.assertEqual(a["person"], "anna-petrova")
        self.assertEqual(self.run_json("people", "find", "@anna_p")["items"][0]["id"], "anna-petrova")
        self.assertEqual(self.run_json("people", "questions")["items"], [])

    def test_name_alone_never_merges_two_addresses(self):
        res = self.run_json("people", "resolve", self.file("o.json", {"items": [
            {"name": "Анна Смирнова", "email": "anna.home@gmail.com", "source": "mail"}]}))
        self.assertEqual(res["items"][0]["match"], "по имени")
        self.assertIn("спросить_владельца", res)
        card = self.run_json("people", "find", "Анна Смирнова")["items"][0]
        self.assertNotIn("anna.home@gmail.com", card["emails"])  # до ответа владельца адрес не привязан
        self.run_json("people", "answer", "1", "нет")
        res = self.run_json("people", "resolve", self.file("o.json", {"items": [
            {"name": "Анна Смирнова", "email": "anna.home@gmail.com", "source": "mail"}]}))
        self.assertEqual(res["items"][0]["match"], "точно")      # теперь это отдельный человек
        self.assertNotEqual(res["items"][0]["person"], "anna-smirnova")
        self.assertNotIn("спросить_владельца", res)

    def test_commitments_status_from_tasks(self):
        today = date.today()
        past = (today - timedelta(days=3)).isoformat()
        soon = (today + timedelta(days=4)).isoformat()
        add = self.run_json("commitments", "add", self.file("c.json", {"items": [
            {"key": "call:7#d1", "what": "Прислать расчёт окупаемости", "owner": "me", "to": "a.smirnova@corp.ru",
             "due": soon, "source": {"kind": "call", "title": "Бюджет 2027", "date": "2026-11-20", "ref": "Созвоны/x.md"},
             "task": {"list": "Из созвонов", "title": "Прислать расчёт окупаемости"}},
            {"key": "call:7#d2", "what": "Согласовать смету", "owner": "me", "to": "Анна Смирнова", "due": past,
             "source": {"kind": "call", "title": "Бюджет 2027"}, "task": {"list": "Из созвонов", "title": "Согласовать смету"}},
            {"key": "call:7#o1", "what": "Подготовить договор", "owner": "Anna Smirnova", "to": "me", "due": soon,
             "source": {"kind": "mail", "title": "Re: договор"}, "task": {"list": "Жду от других", "title": "Анна: договор"}},
            {"key": "call:7#d3", "what": "Позвонить юристу", "owner": "me", "to": "Анна", "source": {"kind": "call"}}]}))
        self.assertEqual([x.get("added") for x in add["items"]], [True] * 4)
        self.assertIn("уточнить", add["items"][3])            # «Анна»: две подходят, имя записано текстом
        again = self.run_json("commitments", "add", self.file("c2.json", {"items": [
            {"key": "call:7#d1", "what": "Прислать расчёт окупаемости", "owner": "me", "to": "a.smirnova@corp.ru"}]}))
        self.assertTrue(again["items"][0]["updated"])          # тот же key не плодит дубль

        self.set_tasks(
            open_=[{"list": "Из созвонов", "title": "Согласовать смету", "due": past, "overdue_days": 3},
                   {"list": "Жду от других", "title": "Анна: договор", "due": soon}],
            done=[{"list": "Из созвонов", "title": "Прислать расчёт окупаемости", "completed": today.isoformat()}])
        chk = self.run_json("commitments", "check")
        self.assertEqual(len(chk["изменилось"]), 3)
        out = self.run_json("commitments", "for", "Анна Смирнова")
        self.assertEqual(out["люди"][0]["person"], "anna-smirnova")
        we = {x["what"]: x for x in out["мы_обещали"]}
        self.assertTrue(we["Прислать расчёт окупаемости"]["статус"].startswith("выполнено"))
        self.assertEqual(we["Согласовать смету"]["overdue_days"], 3)
        self.assertIn("просрочено на 3 дн.", we["Согласовать смету"]["статус"])
        self.assertEqual(we["Прислать расчёт окупаемости"]["источник"], "созвон «Бюджет 2027» 20.11")
        self.assertEqual([x["what"] for x in out["нам_обещали"]], ["Подготовить договор"])
        self.assertNotIn("Позвонить юристу", we)               # неясно кому: в справку о Смирновой не попадает

        self.set_tasks(open_=[], done=[])                      # задачу удалили руками
        self.run_json("commitments", "check")
        rows = self.run_json("commitments", "list", "open")
        smeta = next(x for x in rows["мы_обещали"] if x["what"] == "Согласовать смету")
        self.assertTrue(smeta["статус"].startswith("проверить"))
        self.run_json("commitments", "close", smeta["id"], "отправил", "в", "почте")
        rows = self.run_json("commitments", "list", "done")
        self.assertIn("Согласовать смету", [x["what"] for x in rows["мы_обещали"]])
        view = (self.ws / "Обязательства/Открытые.md").read_text(encoding="utf-8")
        self.assertIn("Подготовить договор", view)
        self.assertNotIn("Согласовать смету", view)
        audit = [json.loads(x) for f in (self.home / "audit").glob("*.jsonl") for x in f.read_text(encoding="utf-8").splitlines()]
        self.assertTrue(any(x.get("cap") == "commitments" and x.get("connector") == "ядро" for x in audit))

    def test_without_tasks_connector(self):
        self.brief("profile", "connectors", json.dumps({}))
        self.run_json("commitments", "add", self.file("c.json", {"items": [
            {"key": "k1", "what": "Ответить по смете", "to": "Анна Петрова", "task": {"title": "Ответить по смете"}}]}))
        out = self.run_json("commitments", "for", "Анна Петрова")
        self.assertIn("не подключены", out["note"])
        self.assertTrue(out["мы_обещали"][0]["статус"].startswith("открыто"))


if __name__ == "__main__":
    unittest.main()
