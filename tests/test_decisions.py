# -*- coding: utf-8 -*-
"""Решения из протоколов (core/decisions.py) и важные люди без контакта (core/touch.py) на поддельной рабочей папке.
Запуск: python3 -m unittest discover -s tests"""
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "core"))

import decisions as D  # noqa: E402
import people as P  # noqa: E402
import touch as T  # noqa: E402

EM = "—"
WS = Path(tempfile.mkdtemp(prefix="brief-dec-"))
OWNER = "Илюша Владельцев"   # короткое имя в профиле, в протоколе «Задачи Ильи»

PROTO = f"""# Склад, 19.11.2026
19.11.2026, 16:00 (30 мин) · Zoom
Участники: Илья Владельцев, Ирина Седова (Склад), Павел Орлов. В записи два голоса; третий по смыслу

## Коротко
Обсудили переезд склада и отчёты для заказчика.

## Решения
- Переезжаем на новый сервер в декабре: старый не тянет отчёты.
- Статус по пятницам в 16:00.

## Задачи Ильи
- [ ] Написать Седовой письмо со списком данных {EM} Ирина Седова {EM} 20.11
- [ ] Проверить дешёвую базу для отчётов {EM} для себя {EM} срок не назван

## Задачи других
- [ ] Прислать выгрузку остатков {EM} Ирина Седова {EM} 21.11
- [ ] Согласовать договор с юристами {EM} Орлов или Седова (?) {EM} на следующей неделе
- [ ] Передать заказчику презентацию {EM} кто (?) {EM} срок не назван
- [ ] Посчитать стоимость хранения {EM} срок не назван
- [ ] Подготовить смету {EM} Павел Орлов {EM} срок не назван

## Открытые вопросы
- Кто звонит поставщику стеллажей.
- Нужен ли второй стенд.
"""

OLD = f"""# Старый созвон
Участники: Илья Владельцев, Анна Смирнова

## Итоги
- Решений не принято.

## Задачи других
- [ ] Что-то без исполнителя {EM} кто (?) {EM} срок не назван
"""


def setUpModule():
    d = WS / "Созвоны"
    d.mkdir(parents=True)
    (d / "2026-11-19 16-00 Склад.md").write_text(PROTO, encoding="utf-8")
    (d / "2026-10-01 10-00 Старый созвон.md").write_text(OLD, encoding="utf-8")
    (WS / "Люди").mkdir()
    (WS / "Люди" / "_важные.md").write_text(
        "# Важные люди\n\nФормат строки: `- Имя Фамилия, кто это, через N дней`\n\n"
        f"- Паша Орлов {EM} заказчик CRM {EM} 14\n- Анна Смирнова {EM} партнёр {EM} напоминать через 30 дней\n"
        "- Олег Никитин, подрядчик, 7\n", encoding="utf-8")
    (WS / "Люди" / "Анна Смирнова.md").write_text("# Анна Смирнова\nПоследний контакт: 28.11.2026 (письмо про счёт)\n",
                                                  encoding="utf-8")


class Parse(unittest.TestCase):
    def setUp(self):
        self.p = D.protocols(WS, OWNER)[0]

    def test_header(self):
        self.assertEqual((self.p["title"], self.p["date"], self.p["time"]), ("Склад", "2026-11-19", "16:00"))
        self.assertEqual(self.p["people"], ["Илья Владельцев", "Ирина Седова", "Павел Орлов"])
        self.assertIn("переезд склада", self.p["short"])

    def test_tasks_mine_by_short_name(self):
        mine = [t["what"] for t in self.p["tasks"] if t["mine"]]
        self.assertEqual(mine, ["Написать Седовой письмо со списком данных", "Проверить дешёвую базу для отчётов"])

    def test_two_parts_is_what_and_due(self):
        t = next(t for t in self.p["tasks"] if t["what"].startswith("Посчитать"))
        self.assertEqual((t["who"], t["due"]), ("", "срок не назван"))

    def test_no_decision_line_skipped(self):
        old = D.protocols(WS, OWNER)[1]
        self.assertEqual(old["decisions"], [])


class Unowned(unittest.TestCase):
    def items(self, tasks=(), hide=()):
        return D.unowned(D.protocols(WS, OWNER), tasks, hide, date(2026, 12, 1))

    def test_reasons(self):
        why = {x["what"]: x["why"] for x in self.items()}
        self.assertEqual(why["Передать заказчику презентацию"], "нет исполнителя")
        self.assertEqual(why["Посчитать стоимость хранения"], "нет исполнителя")
        self.assertEqual(why["Согласовать договор с юристами"], "исполнитель под вопросом")
        self.assertEqual(why["Кто звонит поставщику стеллажей."], "вопрос без хозяина")
        self.assertEqual(why["Подготовить смету"], "без срока")
        self.assertNotIn("Прислать выгрузку остатков", why)       # кто и срок названы
        self.assertNotIn("Нужен ли второй стенд.", why)           # вопрос без «кто»
        self.assertNotIn("Что-то без исполнителя", why)           # протокол старше двух недель

    def test_owner_first(self):
        whys = [x["why"] for x in self.items()]
        self.assertEqual(whys[-1], "без срока")
        self.assertIn(whys[0], ("нет исполнителя",))

    def test_mine_only_when_not_in_tasks(self):
        self.assertIn("ваша, нет в задачах", [x["why"] for x in self.items()])
        tasks = [{"title": "Написать Седовой письмо со списком данных", "due": "2026-11-20"},
                 {"title": "Проверить дешёвую базу для отчётов"}]
        self.assertNotIn("ваша, нет в задачах", [x["why"] for x in self.items(tasks)])

    def test_covered_by_task_with_due(self):
        what = [x["what"] for x in self.items([{"title": "Орлов: подготовить смету", "due": "2026-12-05"}])]
        self.assertNotIn("Подготовить смету", what)
        what = [x["what"] for x in self.items([{"title": "Орлов: подготовить смету"}])]  # срока у задачи нет
        self.assertIn("Подготовить смету", what)

    def test_question_mark_task_does_not_cover(self):
        what = [x["what"] for x in self.items([{"title": "Кто (?): передать заказчику презентацию", "due": "2026-12-05"}])]
        self.assertIn("Передать заказчику презентацию", what)

    def test_hidden(self):
        k = next(x["key"] for x in self.items() if x["what"] == "Подготовить смету")
        self.assertNotIn("Подготовить смету", [x["what"] for x in self.items(hide={k: "2026-12-01"})])


class Journal(unittest.TestCase):
    def test_search(self):
        items = D.journal(D.protocols(WS, OWNER))
        self.assertEqual(len(items), 2)
        top = D.search(items, "почему мы решили переезжать на новый сервер")
        self.assertTrue(top[0]["text"].startswith("Переезжаем на новый сервер"))
        self.assertEqual(top[0]["why"], "Обсудили переезд склада и отчёты для заказчика.")
        self.assertEqual(D.search(items, "почему мы решили")[:2], items[:2])   # одни служебные слова: всё подряд
        self.assertEqual(D.search(items, "бухгалтерия"), [])


class Touch(unittest.TestCase):
    def setUp(self):
        self.book = P.Book(WS, OWNER)
        self.book.new_person("Павел Орлов")
        # Анна Смирнова попадает в справочник из своего досье в «Люди»

    def test_list(self):
        self.assertEqual([(x["name"], x["about"], x["days"]) for x in T.read_list(WS)],
                         [("Паша Орлов", "заказчик CRM", 14), ("Анна Смирнова", "партнёр", 30), ("Олег Никитин", "подрядчик", 7)])

    def check(self, events=(), chats=None):
        return {x["name"]: x for x in T.check(WS, self.book, D.protocols(WS, OWNER), list(events), chats or {},
                                              [{"what": "замечания по CRM", "mine": False, "who": "Павел Орлов"}],
                                              today=date(2026, 12, 10), now="2026-12-10T10:00")}

    def test_last_contact_and_due(self):
        r = self.check()
        orl = r["Павел Орлов"]   # «Паша» в списке, в справочнике полное имя
        self.assertEqual((orl["last"]["date"], orl["since"], orl["due"]), ("2026-11-19", 21, True))
        self.assertEqual(orl["they_owe"], ["замечания по CRM"])
        self.assertEqual(r["Анна Смирнова"]["last"]["how"], "письмо про счёт")   # из досье
        self.assertFalse(r["Анна Смирнова"]["due"])
        self.assertTrue(r["Олег Никитин"]["due"])   # контакта не нашлось вовсе
        self.assertEqual(list(r)[0], "Олег Никитин")

    def test_meeting_ahead_and_chat(self):
        ev = [{"title": "Сверка", "start": "2026-12-12T11:00", "attendees": ["Orlov Pavel", "Vladeltsev Ilya"]}]
        self.assertFalse(self.check(ev)["Павел Орлов"]["due"])
        chats = {"Паша Орлов": [{"chat": "Павел Орлов", "type": "личный", "last_at": "2026-12-09T18:00"},
                                {"chat": "Павел Сидоров", "type": "личный", "last_at": "2026-12-10T09:00"}]}
        orl = self.check(chats=chats)["Павел Орлов"]
        self.assertEqual((orl["last"]["how"], orl["since"]), ("Telegram", 1))   # чат однофамильца по имени не берём

    def test_short_first_name(self):
        self.assertEqual(P.first_forms("Саша Иванов"), {"саша", "александр"})
        self.assertTrue(D.is_me("Александра", "Саша"))
        self.assertFalse(D.is_me("других", "Саша"))


if __name__ == "__main__":
    unittest.main()
