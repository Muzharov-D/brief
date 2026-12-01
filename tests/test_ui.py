# -*- coding: utf-8 -*-
"""Окно Огонька (core/ui.py): разбор заметок, человек в задаче, источник из протокола, доска из поддельных
ответов коннекторов, запись только через `brief run`. Запуск: python3 -m unittest discover -s tests"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="brief-ui-"))
os.environ["BRIEF_HOME"] = str(TMP / "home")
WS = TMP / "Brief"
(TMP / "home").mkdir()
WS.mkdir()
PROFILE = {"name": "Илья Владельцев", "workspace": str(WS), "setup_done": True,
           "connectors": {"tasks": "apple-reminders", "calendar": "apple-calendar"}}
(TMP / "home" / "profile.json").write_text(json.dumps(PROFILE, ensure_ascii=False), encoding="utf-8")
sys.path.insert(0, str(REPO / "core"))

import ui  # noqa: E402

SAVED = {}


def setUpModule():
    """Ядро могли загрузить и подменить другие тесты со своим BRIEF_HOME: профиль, привязки и рабочую папку
    подменяем перед своими тестами и возвращаем после, чтобы тест никогда не читал настоящую рабочую папку."""
    for k in ("load_profile", "bound_pairs", "STATE"):
        SAVED[k] = getattr(ui.brief, k)
    SAVED["ws"] = ui.ws
    ui.brief.load_profile = lambda: dict(PROFILE)
    ui.brief.bound_pairs = lambda p: list((p.get("connectors") or {}).items())
    ui.brief.STATE = TMP / "home" / "state"
    ui.ws = lambda: WS


def tearDownModule():
    ui.ws = SAVED.pop("ws")
    for k, v in SAVED.items():
        setattr(ui.brief, k, v)

NAMES = ["Павел Орлов", "Олег Никитин", "Ирина Седова", "Анна Смирнова"]
PROTO = "Созвоны/2026-11-19 16-00 Склад.md"


class Notes(unittest.TestCase):
    def test_call(self):
        o = ui.parse_notes("Созвон: Склад, 19.11\nПротокол: /x/Созвоны/a.md\nещё строка")
        self.assertEqual((o["kind"], o["label"], o["protocol"], o["text"]), ("call", "Склад, 19.11", "/x/Созвоны/a.md", "ещё строка"))

    def test_telegram_and_mail(self):
        self.assertEqual(ui.parse_notes("Где: Telegram, Анна Смирнова")["kind"], "tg")
        self.assertEqual(ui.parse_notes("Источник: письмо от a@b.ru")["kind"], "mail")
        self.assertEqual(ui.parse_notes("просто текст")["kind"], "note")


class Person(unittest.TestCase):
    def who(self, title, notes=""):
        return ui.person_of({"title": title}, ui.parse_notes(notes), NAMES)

    def test_prefix_and_book(self):
        self.assertEqual(self.who("Седова: серия встреч"), "Ирина Седова")
        self.assertEqual(self.who("Миша: тезисы к выступлению"), "Миша")

    def test_not_a_person(self):  # заголовки мониторинга с двоеточием не люди
        self.assertEqual(self.who("Render: api упал"), "")
        self.assertEqual(self.who("GitHub: токен истекает"), "")

    def test_inflected_surname(self):
        self.assertEqual(self.who("Обсудить с Орловым СРЕДУ"), "Павел Орлов")
        self.assertEqual(self.who("Написать Смирновой"), "Анна Смирнова")
        self.assertEqual(self.who("Сделать то, о чём просил Никитин"), "Олег Никитин")

    def test_from_chat(self):
        self.assertEqual(self.who("Ответить про смету", "Где: Telegram, Ivan Petrov"), "Ivan Petrov")


class Origin(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        f = WS / PROTO
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("# Склад\n\n## Решения\n- Запросить тестовые данные - Ирина Седова\n"
                     "- Поставить серию встреч по пятницам 16:00 до 14.12 - Ирина Седова - 20.11\n"
                     "- Прислать ссылку на запись - Ирина Седова\n", encoding="utf-8")

    def test_quote_with_key_line(self):
        o = ui.origin({"title": "Седова: серия встреч по пятницам 16:00", "notes": f"Созвон: Склад, 19.11\nПротокол: {PROTO}"})
        self.assertEqual(o["protocol"], PROTO)
        key = [x["text"] for x in o["lines"] if x["key"]]
        self.assertEqual(key, ["Поставить серию встреч по пятницам 16:00 до 14.12 - Ирина Седова - 20.11"])

    def test_old_absolute_path_after_move(self):  # задача записана, когда рабочая папка была в другом месте
        o = ui.origin({"title": "серия встреч", "notes": "Протокол: /Users/x/Documents/Брифинги/" + PROTO})
        self.assertEqual(o.get("protocol"), PROTO)

    def test_outside_workspace_not_read(self):
        o = ui.origin({"title": "пароль", "notes": "Протокол: /etc/passwd"})
        self.assertNotIn("lines", o)
        self.assertNotIn("protocol", o)


class Board(unittest.TestCase):
    def setUp(self):
        self.calls = []
        today = "2026-12-01"
        self.answers = {
            ("tasks", "list"): {"today": today, "lists": ["Задачи", "Жду от других", "Брифинг"], "due": [
                {"id": "A", "title": "Седова: серия встреч", "list": "Жду от других", "due": "2026-11-20", "overdue_days": 11,
                 "key": "call:1#o2", "created": "2026-11-19T17:15", "notes": f"Созвон: Склад, 19.11\nПротокол: {PROTO}"},
                {"id": "B", "title": "Позвонить в банк", "list": "Задачи", "due": today, "time": "15:00", "created": "2026-11-30T10:00"}],
                "agent_lists_undated": [{"id": "C", "title": "Свежая из переписки", "list": "Из переписки", "key": "mail:9",
                                         "created": "2026-11-30T09:00", "notes": "Где: Telegram, Анна Смирнова"}]},
            ("tasks", "done"): {"completed": [{"id": "D", "title": "Старое", "list": "Задачи", "completed": "2026-11-29"}]},
            ("calendar", "72"): {"events": [{"title": "Sync", "start": "2026-12-01T16:00", "end": "2026-12-01T16:30",
                                             "attendees": ["Sedova Irina", "me@x"], "me": "me@x", "organizer": "me@x"},
                                            {"title": "Отменена", "start": "2026-12-01T10:00", "canceled": True}]},
            ("approvals", "list"): {"ждут": [{"n": 3, "what": "Письмо Смирновой"}]},
        }

    def sh(self, args, timeout=300):
        self.calls.append(args)
        if args[2] in ("update", "add"):  # файл задания удаляется сразу после вызова: читаем его здесь
            self.sent = json.loads(Path(args[3]).read_text(encoding="utf-8"))
        return self.answers.get((args[1], args[2]), {"ok": True})

    def test_board(self):
        b = ui.board(self.sh)
        self.assertEqual(b["errors"], {})
        self.assertNotIn("Брифинг", b["lists"])
        t = {x["id"]: x for x in b["tasks"]}
        self.assertTrue(t["A"]["waiting"] and t["A"]["agent"])
        self.assertEqual(t["C"]["who"], "Анна Смирнова")
        self.assertTrue(t["C"]["inbox"])
        self.assertFalse(t["B"]["agent"])
        self.assertEqual([m["title"] for m in b["meetings"]], ["Sync"])
        self.assertEqual(b["approvals"][0]["n"], 3)
        self.assertTrue(b["can_update"])
        self.assertEqual([x["id"] for x in b["done"]], ["D"])

    def test_seen_leaves_inbox(self):
        ui.mark_seen(["C"])
        t = {x["id"]: x for x in ui.board(self.sh)["tasks"]}
        self.assertFalse(t["C"]["inbox"])

    def test_writes_go_through_brief_run(self):
        ui.api("update", {"items": [{"id": "B", "due": "2026-12-02", "evil": 1}]}, self.sh)
        self.assertEqual(self.sent["items"][0], {"id": "B", "due": "2026-12-02"})
        ui.api("add", {"title": "Новая", "list": "Задачи"}, self.sh)
        ui.api("approval", {"action": "confirm", "n": 3}, self.sh)
        heads = [tuple(c[:3]) for c in self.calls]
        self.assertIn(("run", "tasks", "update"), heads)
        self.assertIn(("run", "tasks", "add"), heads)
        self.assertIn(("run", "approvals", "confirm"), heads)

    def test_open_only_inside_workspace(self):
        r = ui.api("open", {"path": "../../etc/passwd"}, self.sh)
        self.assertIn("error", r)


class Wizard(unittest.TestCase):
    def test_main_page_after_setup(self):
        import wizard
        self.assertIn("ui_", Path(wizard.__file__).read_text(encoding="utf-8"))
        r = wizard.api("ui_seen", {"ids": ["Z"]})
        self.assertNotIn("error", r)


if __name__ == "__main__":
    unittest.main()
