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
           "connectors": {"tasks": "apple-reminders", "calendar": "apple-calendar", "mail": "apple-mail", "draft": "apple-mail"}}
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

    def test_latin_name_matches_book(self):  # Exchange пишет «Nikitin Oleg», «Evgeniy»: это те же люди из справочника
        for a, b in (("Evgeniy", "Евгений"), ("Dmitriy", "Дмитрий"), ("Anastasiia", "Анастасия"), ("Nikitin", "Никитин")):
            self.assertEqual(ui.P.skeleton(a), ui.P.skeleton(b))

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
                                             "attendees": ["Sedova Irina", "me@x (принял)"], "me": "me@x", "organizer": "me@x",
                                             "links": ["https://zoom.us/j/1?pwd=a&amp;omn=2"]},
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
        self.assertEqual(b["meetings"][0]["people"], ["Sedova Irina"])   # себя с припиской «(принял)» не считаем
        self.assertTrue(b["meetings"][0]["i_organize"])
        self.assertEqual(b["meetings"][0]["links"], ["https://zoom.us/j/1?pwd=a&omn=2"])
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


class Leader(unittest.TestCase):
    """Кто молчит, напомнить, поручить, попросить перенести встречу."""

    @classmethod
    def setUpClass(cls):
        import leader
        from datetime import datetime
        cls.L = leader
        book = ui.P.Book(WS, PROFILE["name"])
        book.data["people"].append({"id": "p-orlov", "name": "Павел Орлов", "role": "", "org": "", "aliases": [], "emails": ["p.orlov@example.ru"],
                                    "tg_ids": [], "tg_usernames": [], "bitrix_ids": [], "not_same": [], "added": "", "updated": ""})
        book.save()
        cls.book = ui.P.Book(WS, PROFILE["name"])
        cls.S = leader.Silence(cls.book, now=datetime(2026, 12, 1, 12, 0))

    def mail(self, at, frm, to, subj, body=""):
        return {"received": at, "from": frm, "to": to, "subject": subj, "body": body, "account": "Work"}

    def test_mail_question_without_answer(self):
        me = "Илья <ilya@corp.ru>"
        sent = [self.mail("2026-11-25T10:00", me, ["p.orlov@example.ru"], "Смета", "Павел, пришлите, пожалуйста, смету до пятницы. От: старое письмо?"),
                self.mail("2026-11-25T11:00", me, ["a@x.ru"], "Accepted: Синк", "?"),
                self.mail("2026-11-25T12:00", me, ["b@x.ru"], "Отчёт", "Спасибо, всё получил."),
                self.mail("2026-11-30T12:00", me, ["c@x.ru"], "Свежий", "Когда будет договор?"),
                self.mail("2026-11-24T09:00", me, ["d@x.ru"], "Счёт", "С нашей стороны правок нет, ждём счёт")]
        inbox = [self.mail("2026-11-26T09:00", "Бухгалтерия <buh@x.ru>", ["ilya@corp.ru"], "RE: Счёт")]
        got = self.S.mail(sent, inbox)
        self.assertEqual([(x["who"], x["days"]) for x in got], [("Павел Орлов", 6)])
        self.assertEqual(got[0]["ask"], "Павел, пришлите, пожалуйста, смету до пятницы.")

    def test_telegram(self):
        chats = [{"type": "личный", "chat": "Павел Орлов", "chat_id": 5, "unread": 0,
                  "messages": [{"at": "2026-11-26 10:00", "from": "Павел Орлов", "text": "Привет"},
                               {"at": "2026-11-26 10:05", "from": "я", "text": "Скинь, пожалуйста, договор"},
                               {"at": "2026-11-26 10:06", "from": "я", "text": "Можешь сегодня?"}]},
                 {"type": "личный", "chat": "Ответил, но не прочитано", "chat_id": 6, "unread": 2,
                  "messages": [{"at": "2026-11-20 10:00", "from": "я", "text": "Когда созвон?"}]},
                 {"type": "группа", "chat": "Команда", "chat_id": 7, "unread": 0,
                  "messages": [{"at": "2026-11-20 10:00", "from": "я", "text": "Кто сделает?"}]}]
        got = self.S.telegram(chats)
        self.assertEqual([(x["who"], x["ask"], x["chat_id"]) for x in got], [("Павел Орлов", "Можешь сегодня?", 5)])

    def test_texts(self):
        t = self.L.nudge_text({"who": "Павел Орлов", "via": "mail", "sent": "2026-11-25T10:00", "ask": "Пришлите смету?"}, "Илья Владельцев")
        self.assertTrue(t.startswith("Павел, добрый день!"))
        self.assertIn("письмо от 25.11: «Пришлите смету?»", t)
        self.assertTrue(t.endswith("Илья"))
        d = self.L.delegate_text("Подготовить КП для склада", "Павел Орлов", "2026-12-04", "", "Илья Владельцев")
        self.assertIn("Прошу подготовить КП для склада до 04.12.", d)
        self.assertNotIn("—", d + t)

    def sh(self, args, timeout=300):
        self.calls.append(args)
        f = next((a for a in args[2:] if a.endswith(".json")), None)  # файл задания удаляется сразу после вызова
        if f:
            self.sent[" ".join(a for a in args[1:] if a != f)] = json.loads(Path(f).read_text(encoding="utf-8"))
        if args[1] == "draft":
            return {"drafts_saved": [{"subject": "x"}], "skipped": []}
        return {"ok": True, "changed": [{}], "not_found": [], "failed": []}

    def test_delegate(self):
        self.calls, self.sent = [], {}
        r = ui.api("delegate", {"task": {"id": "T1", "title": "Подготовить смету"}, "person": "p-orlov", "due": "2026-12-04"}, self.sh)
        self.assertTrue(r["draft"] and r["task"] and r["promise"])
        self.assertEqual(self.sent["draft"]["items"][0]["to"], ["p.orlov@example.ru"])
        upd = self.sent["tasks update"]["items"][0]
        self.assertEqual((upd["list"], upd["title"], upd["due"]), ("Жду от других", "Орлов: Подготовить смету", "2026-12-04"))
        prom = self.sent["commitments add"]["items"][0]
        self.assertEqual((prom["owner"], prom["to"], prom["due"]), ("p-orlov", "me", "2026-12-04"))

    def test_nudge_and_hide(self):
        self.calls, self.sent = [], {}
        item = {"key": "mail:k1", "via": "mail", "who": "Павел Орлов", "to": ["p.orlov@example.ru"], "subject": "Смета",
                "sent": "2026-11-25T10:00", "ask": "Пришлите смету?", "account": "Work", "days": 6}
        r = ui.api("nudge", {"item": item}, self.sh)
        self.assertTrue(r["draft"])
        d = self.sent["draft"]["items"][0]
        self.assertEqual((d["subject"], d["account"]), ("Re: Смета", "Work"))
        self.assertIn("mail:k1", ui.load_state()["nudged"])
        ui.api("silent_hide", {"key": "mail:k2"}, self.sh)
        self.assertIn("mail:k2", ui.load_state()["silent_hide"])

    def test_move_meeting_and_urls(self):
        self.calls, self.sent = [], {}
        r = ui.api("move_meeting", {"event": {"title": "Бюджет", "start": "2026-12-02T11:00:00+03:00", "organizer": "Павел Орлов",
                                              "organizer_email": "p.orlov@example.ru"}}, self.sh)
        self.assertTrue(r["draft"])
        self.assertIn("На «Бюджет» 02.12 в 11:00", r["text"])
        self.assertIn("error", ui.api("move_meeting", {"event": {"title": "Без адреса"}}, self.sh))
        self.assertIn("error", ui.api("open_url", {"url": "https://evil.example/x"}, self.sh))

    def test_person_not_a_verb(self):
        self.assertEqual(ui.person_of({"title": "Написать Орлову: как поставить пак"}, {}, ["Павел Орлов"]), "Павел Орлов")


class Focus(unittest.TestCase):
    """Три главных дела и карточка перед встречей (core/focus.py)."""
    def board(self):
        today = "2026-12-01"
        t = lambda i, title, **k: {"id": i, "title": title, "who": "", "due": "", "time": "", "waiting": False, **k}  # noqa: E731
        return {"today": today, "now": f"{today}T15:55",
                "tasks": [t("1", "Купить бумагу", due="2026-11-28"),
                          t("2", "Смета для склада", who="Ирина Седова", due="2026-11-27", promise={"mine": True}),
                          t("3", "Позвонить в банк", due=today, time="17:00"),
                          t("4", "Орлов: тезисы к созвону", who="Павел Орлов"),
                          t("5", "Отчёт", due=today),
                          t("6", "Седова: серия встреч", who="Ирина Седова", waiting=True, due="2026-11-20"),
                          t("7", "Когда-нибудь", due="2026-12-09")],
                "meetings": [{"title": "Sync", "start": f"{today}T16:00+03:00", "end": f"{today}T16:30+03:00",
                              "people": ["Ирина Седова"], "links": ["https://teams.microsoft.com/x"], "emails": ["i.sedova@x.ru"]},
                             {"title": "Орлов и склад", "start": f"{today}T18:00", "end": f"{today}T18:30", "people": [], "links": []},
                             {"title": "Утро", "start": f"{today}T09:00", "end": f"{today}T09:30", "people": ["Анна Смирнова"], "links": []}],
                "promises": [{"what": "Прислать ссылку на запись", "mine": False, "who": "Ирина Седова", "due": "2026-11-29", "status": "open",
                              "task": {"id": "6"}}]}

    def test_three(self):
        import focus as F
        r = F.pick(self.board())
        self.assertEqual([x["id"] for x in r["three"]], ["2", "4", "3"])
        self.assertIn("обещали Ирине Седовой, просрочено на 4 дня", r["three"][0]["why"])
        self.assertIn("встреча с Ириной Седовой в 16:00", r["three"][0]["why"])
        self.assertEqual(r["three"][1]["why"], "встреча с Павлом Орловым в 18:00")  # фамилия в теме встречи
        self.assertEqual(r["rest"], 2)   # «Отчёт» и «Купить бумагу»; чужие и будущие не считаются
        self.assertEqual([x["id"] for x in F.pick(self.board(), ["2"])["three"]], ["4", "3", "5"])

    def test_two_per_person(self):
        import focus as F
        b = self.board()
        b["tasks"] += [{"id": f"o{i}", "title": f"Орлову {i}", "who": "Павел Орлов", "due": "2026-11-20", "waiting": False} for i in range(3)]
        three = F.pick(b)["three"]
        self.assertEqual(sum(x["who"] == "Павел Орлов" for x in three), 2)

    def test_card_soon_once(self):
        import focus as F
        b = self.board()
        self.assertEqual([m["title"] for m in F.soon(b)], ["Sync"])
        self.assertEqual(F.soon(b, [F.key(b["meetings"][0])]), [])
        self.assertEqual(F.soon({**b, "now": "2026-12-01T15:50"}), [])  # за 10 минут ещё рано

    def test_card_text(self):
        import focus as F
        b = self.board()
        inbox = [{"from": "Ирина Седова <i.sedova@x.ru>", "received": "2026-11-30T11:20+03:00", "subject": "Тестовые данные",
                  "body": "Добрый день! Данные готовы. Когда сможете посмотреть? От: кто-то старый", "replied": False},
                 {"from": "Олег Никитин <o@x.ru>", "received": "2026-11-30T12:00", "subject": "Другое", "body": "Вопрос?"}]
        chats = [{"type": "личный", "chat": "Ирина Седова", "unread": 2, "messages": [{"from": "Ирина", "text": "Секрет?", "at": "2026-12-01T10:00"}]}]
        c = F.card(b, b["meetings"][0], inbox, chats, [], ["i.sedova@x.ru"])
        self.assertEqual(c["minutes"], 5)
        self.assertEqual([x["what"] for x in c["we"]], ["Смета для склада"])
        self.assertEqual([x["what"] for x in c["they"]], ["Прислать ссылку на запись"])
        self.assertEqual(c["last"]["subject"], "Тестовые данные")   # непрочитанный чат не читаем
        self.assertEqual(c["question"]["text"], "Когда сможете посмотреть?")
        text = F.text_of(c)
        self.assertTrue(text.startswith("<b>Через 5 мин, 16:00: Sync</b>"))
        self.assertIn("Смета для склада: просрочено на 4 дня", text)
        self.assertIn(">Teams</a>", text)
        self.assertNotIn("Секрет", text)
        self.assertNotIn("\u2014", text)  # без длинного тире

    def test_skip_api(self):
        r = ui.api("focus_skip", {"id": "2"}, lambda *a: {})
        self.assertEqual(r["skip"], ["2"])
        r = ui.api("focus_skip", {"id": "2", "back": True}, lambda *a: {})
        self.assertEqual(r["skip"], [])


class Atomic(unittest.TestCase):
    def test_parallel_writes_do_not_collide(self):  # агенты стартуют в одну минуту и пишут один файл состояния
        import threading
        import governance
        target = TMP / "home" / "state" / "sources-test.json"
        errors = []

        def w(i):
            try:
                for _ in range(30):
                    governance.write_json(target, {"i": i})
            except Exception as e:  # noqa: BLE001
                errors.append(e)
        ts = [threading.Thread(target=w, args=(i,)) for i in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(errors, [])
        self.assertIn(json.loads(target.read_text())["i"], range(6))
        self.assertEqual(list(target.parent.glob("*.tmp")), [])


class Team(unittest.TestCase):
    """К разговору, пересечения, надёжность команды."""
    def test_agenda_command(self):
        ws = TMP / "agenda"
        b = ui.P.Book(ws, "Илья Владельцев")
        b.new_person("Павел Орлов")
        b.save()
        run = lambda *a: json.loads(ui.P.command(list(a), ws)[1])  # noqa: E731
        self.assertEqual(run("agenda", "add", "Орлов", "обсудить", "нагрузку")["added"]["n"], 1)
        self.assertEqual(run("agenda", "add", "Павел Орлов", "Обсудить нагрузку")["added"]["n"], 1)  # повтор не множится
        run("agenda", "add", "Орлов", "отпуск в январе")
        self.assertEqual([a["text"] for a in run("agenda", "Орлов")["items"][0]["к_разговору"]], ["обсудить нагрузку", "отпуск в январе"])
        self.assertEqual([a["n"] for a in run("agenda", "done", "Орлов", "1")["к_разговору"]], [2])
        self.assertIn("error", run("agenda", "add", "Сидоров", "x"))

    def test_card_shows_agenda(self):
        import focus as F
        b = Focus.board(None)
        b["people"] = [{"id": "irina", "name": "Ирина Седова", "agenda": [{"n": 1, "text": "отпуск в январе"}]},
                       {"id": "pavel", "name": "Павел Орлов", "agenda": [{"n": 1, "text": "не про эту встречу"}]}]
        c = F.card(b, b["meetings"][0])
        self.assertEqual([a["text"] for a in c["agenda"]], ["отпуск в январе"])
        self.assertIn("<b>К разговору</b>\n• отпуск в январе", F.text_of(c))

    def test_clashes(self):
        import focus as F
        b = Focus.board(None)
        b["meetings"].append({"title": "Склад", "start": "2026-12-01T16:15", "end": "2026-12-01T17:00", "people": ["Олег Никитин"], "links": []})
        b["meetings"].append({"title": "Отказался", "start": "2026-12-01T16:00", "end": "2026-12-01T17:00", "people": ["Анна Смирнова"],
                              "links": [], "my_status": "отклонил"})
        b["tasks"] += [{"id": "t1", "title": "Созвон с Орловым", "who": "Павел Орлов", "due": "2026-12-02", "time": "15:00", "waiting": False},
                       {"id": "t2", "title": "Созвон с Седовой", "who": "Ирина Седова", "due": "2026-12-02", "time": "15:00", "waiting": False},
                       {"id": "t3", "title": "Седова: смета", "who": "Ирина Седова", "due": "2026-12-01", "time": "16:10", "waiting": False},
                       {"id": "t4", "title": "Позвонить в банк", "due": "2026-12-01", "time": "16:20", "waiting": False}]
        cl = F.clashes(b)
        kinds = [(c["kind"], c["at"][11:16]) for c in cl]
        self.assertIn(("встречи", "16:15"), kinds)                  # Sync 16:00-16:30 и Склад 16:15
        self.assertIn(("дело и встреча", "16:20"), kinds)          # банк во время встречи
        self.assertNotIn(("дело и встреча", "16:10"), kinds)       # дело для Седовой на встрече с ней же: не пересечение
        self.assertEqual(sum(k == "встречи" for k, _ in kinds), 1)  # отклонённая встреча не считается
        self.assertIn("на 15:00 обещано и Павлу Орлову, и Ирине Седовой", [c["text"] for c in cl])

    def test_reliability(self):
        from datetime import date
        reg = ui.C.Registry.__new__(ui.C.Registry)
        reg.items = [
            {"owner": "irina", "owner_name": "Ирина Седова", "due": "2026-11-20", "status": "done", "done_at": "2026-11-19"},
            {"owner": "irina", "owner_name": "Ирина Седова", "due": "2026-11-20", "status": "done", "done_at": "2026-11-25"},
            {"owner": "irina", "owner_name": "Ирина Седова", "due": "2026-11-28", "status": "open"},
            {"owner": "irina", "owner_name": "Ирина Седова", "due": "", "status": "open"},
            {"owner": "irina", "owner_name": "Ирина Седова", "due": "2026-11-10", "status": "dropped"},
            {"owner": "me", "to": "irina", "due": "2026-11-10", "status": "open"}]
        r = reg.reliability(date(2026, 12, 1))["irina"]
        self.assertEqual((r["on_time"], r["late"], r["overdue"], r["total"]), (1, 1, 1, 3))
        self.assertEqual(r["text"], "в срок 1 из 3, сейчас просрочено 1")

    def test_team_from_tasks(self):
        import focus as F
        b = {"today": "2026-12-01", "people": [{"id": "irina", "name": "Ирина Седова"}],
             "tasks": [{"title": "Седова: смета", "who": "Ирина Седова", "due": "2026-11-28", "waiting": True},
                       {"title": "Орлов: отчёт", "who": "Орлов", "due": "2026-12-05", "waiting": True},
                       {"title": "Своя", "who": "Ирина Седова", "due": "2026-11-28", "waiting": False}],
             "done": [{"title": "Седова: данные", "who": "Седова", "due": "2026-11-20", "done": "2026-11-19", "waiting": True},
                      {"title": "Орлов: счёт", "who": "Павел Орлов", "due": "2026-11-20", "done": "2026-11-24", "waiting": True}]}
        rel = {"irina": {"person": "irina", "name": "Ирина Седова", "on_time": 1, "late": 0, "overdue": 0}}
        t = {r["name"]: r for r in F.team(b, rel)}
        self.assertEqual(t["Ирина Седова"]["text"], "в срок 2 из 3, сейчас просрочено 1")
        self.assertEqual(t["Орлов"]["text"], "в срок 0 из 1")   # срок ещё не прошёл: открытая не считается
        self.assertEqual(list(t)[0], "Орлов")                    # хуже всех первым


if __name__ == "__main__":
    unittest.main()
