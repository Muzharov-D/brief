# -*- coding: utf-8 -*-
"""Встречи без смысла (core/meetings.py), передача дел и отчёт за неделю (core/report.py) на поддельных данных.
Запуск: python3 -m unittest discover -s tests"""
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "core"))

import meetings as M  # noqa: E402
import report as R  # noqa: E402

NOW = "2026-12-01T10:00"
ME = "Vladeltsev Ilya"
ZOOM = "https://zoom.us/j/123?pwd=abc\nИдентификатор конференции: 123 456 789\nКод доступа: 777"


def ev(title, start, people=3, org="Orlov Pavel", notes=ZOOM, **kw):
    att = [ME, org] + [f"Person{i} Test" for i in range(max(0, people - 2))]
    return dict(title=title, start=start, end=start, attendees=att, me=ME, organizer=org,
                attendee_emails=[f"{a.split()[0].lower()}@example.com" for a in att], notes=notes, **kw)


def proto(title, day, mine=0, decisions=1):
    return {"title": title, "date": day, "decisions": [{"text": "решили"}] * decisions,
            "tasks": [{"mine": True}] * mine + [{"mine": False}]}


class Series(unittest.TestCase):
    def test_series_of(self):
        self.assertEqual(M.series_of("Склад: встреча 10"), M.series_of("Склад: встреча 11"))
        self.assertEqual(M.series_of("Canceled: Склад: встреча 12"), M.series_of("Склад: встреча 10"))
        self.assertEqual(M.series_of("Запуск 2.0 (бронь)"), M.series_of("Запуск"))

    def test_agenda_text(self):
        self.assertEqual(M.agenda_text(ZOOM), "")
        self.assertIn("Бюджет на январь", M.agenda_text(ZOOM + "\n1. Бюджет на январь\n2. Кто ведёт закупку"))


class Check(unittest.TestCase):
    def test_big_meeting_without_agenda(self):
        r = M.check([ev("Общее собрание", "2026-12-03T15:30", people=27)], [], now=NOW)
        self.assertEqual(len(r), 1)
        self.assertEqual(r[0]["offer"], "deputy")
        self.assertEqual(r[0]["people"], 27)
        self.assertIn("нет повестки", r[0]["reasons"])
        self.assertEqual(r[0]["organizer_email"], "orlov@example.com")

    def test_two_people_without_agenda_is_fine(self):
        self.assertEqual(M.check([ev("Разговор", "2026-12-02T11:00", people=2)], [], now=NOW), [])

    def test_small_without_agenda(self):
        r = M.check([ev("Сверка", "2026-12-02T11:00", people=4)], [], now=NOW)
        self.assertEqual((r[0]["offer"], r[0]["reasons"]), ("agenda", ["нет повестки"]))

    def test_with_agenda_skipped(self):
        notes = ZOOM + "\nПовестка: бюджет склада на январь, кто ведёт закупку стеллажей, сроки переезда"
        self.assertEqual(M.check([ev("Сверка", "2026-12-02T11:00", people=4, notes=notes)], [], now=NOW), [])

    def test_useless_series(self):
        past = [ev(f"Склад: встреча {i}", f"2026-11-{d}T16:00") for i, d in ((7, "07"), (8, "14"), (9, "21"))]
        nxt = ev("Склад: встреча 10", "2026-12-05T16:00", notes=ZOOM + "\nПовестка: остатки, выгрузка, переезд склада в декабре")
        protos = [proto("Склад: встреча 8", "2026-11-14"), proto("Склад: встреча 9", "2026-11-21")]
        r = M.check(past + [nxt], protos, now=NOW)
        self.assertEqual(r[0]["offer"], "decline")
        self.assertEqual(r[0]["history"]["held"], 3)
        # стоило появиться одной задаче для владельца, и серия уже не бесполезна
        protos[0]["tasks"].append({"mine": True})
        self.assertEqual(M.check(past + [nxt], protos, now=NOW), [])

    def test_skips_own_declined_past_far(self):
        own = ev("Моя", "2026-12-02T11:00", people=12, org=ME)
        declined = ev("Отклонил", "2026-12-02T12:00", people=12, my_status="отклонил")
        past = ev("Прошла", "2026-11-30T12:00", people=12)
        far = ev("Далеко", "2026-12-20T12:00", people=12)
        self.assertEqual(M.check([own, declined, past, far], [], now=NOW), [])

    def test_hidden(self):
        e = ev("Общее собрание", "2026-12-03T15:30", people=27)
        k = M.check([e], [], now=NOW)[0]
        self.assertEqual(M.check([e], [], hide={k["key"]: "2026-12-01"}, now=NOW), [])
        self.assertEqual(M.check([e], [], hide={"series:" + k["series"]: "2026-12-01"}, now=NOW), [])


class Drafts(unittest.TestCase):
    m = {"title": "Общее собрание", "start": "2026-12-03T15:30", "organizer": "Павел Орлов"}

    def test_texts(self):
        t = M.draft_text("deputy", self.m, "Илья Владельцев", "Ирина Седова")
        self.assertTrue(t.startswith("Павел, добрый день!"))
        self.assertIn("03.12 в 15:30", t)
        self.assertIn("придёт Ирина Седова", t)
        self.assertTrue(t.endswith("Илья"))
        self.assertIn("повестку", M.draft_text("agenda", self.m, "Илья Владельцев"))
        self.assertIn("меня не будет", M.draft_text("decline", self.m, "Илья Владельцев"))
        self.assertTrue(M.draft_text("agenda", dict(self.m, organizer="Orlov Pavel"), "Илья").startswith("Добрый день!"))

    def test_subject(self):
        self.assertEqual(M.subject("decline", self.m), "Не смогу: Общее собрание")


BOARD = {
    "today": "2026-12-01",
    "tasks": [
        {"title": "Сдать смету", "due": "2026-12-03", "who": "Павел Орлов"},
        {"title": "Старое дело", "due": "2026-11-20"},
        {"title": "Склад (Седова): выгрузка остатков", "due": "2026-11-21", "who": "Ирина Седова", "waiting": True,
         "origin": {"label": "письмо «Остатки»"}},
        {"title": "Посмотреть договор", "who": "Анна Смирнова"},
        {"title": "Далёкое", "due": "2026-12-30"},
    ],
    "done": [{"title": "Отправить счёт", "done": "2026-11-28T12:00", "who": "Олег Никитин"},
             {"title": "Утренний брифинг", "done": "2026-11-29T08:00", "list": "Брифинг"},
             {"title": "Давнее", "done": "2026-11-01T12:00"}],
    "promises": [{"id": "p1", "mine": True, "who": "Олег Никитин", "what": "прислать акт", "due": "2026-12-04"},
                 {"id": "p2", "mine": False, "who": "Анна Смирнова", "what": "замечания по CRM"}],
    "meetings": [{"title": "Сверка", "start": "2026-12-02T11:00", "people": ["Павел Орлов"], "organizer": "Павел Орлов",
                  "links": ["https://zoom.us/j/1"]},
                 {"title": "Отменена", "start": "2026-12-02T12:00", "canceled": True},
                 {"title": "После", "start": "2026-12-10T12:00"}],
}


class Handover(unittest.TestCase):
    def setUp(self):
        unowned = [{"what": "Передать презентацию", "why": "нет исполнителя", "meeting": "Склад", "date": "2026-11-19"},
                   {"what": "Своё", "why": "ваша, нет в задачах", "meeting": "Склад", "date": "2026-11-19"}]
        touch = [{"name": "Анна Смирнова", "about": "партнёр", "text": "не виделись 40 дней", "due": True}]
        self.t = R.handover(BOARD, "Илья Владельцев", "Ирина Седова", "2026-12-02", "2026-12-08", unowned, touch)

    def test_sections(self):
        t = self.t
        self.assertTrue(t.startswith("# Передача дел: 02.12–08.12"))
        self.assertIn("От: Илья Владельцев. Кому: Ирина Седова", t)
        self.assertIn("- Старое дело · просрочено с 20.11", t)
        self.assertIn("- Сдать смету · до 03.12 · для Павел Орлов", t)
        self.assertNotIn("Далёкое", t)
        self.assertIn("02.12 11:00 · Сверка · Павел Орлов · собирает Павел Орлов · https://zoom.us/j/1", t)
        self.assertNotIn("Отменена", t)
        self.assertNotIn("После", t)
        self.assertIn("- Ирина Седова: выгрузка остатков · просрочено с 21.11 · откуда: письмо «Остатки»", t)
        self.assertIn("- Анна Смирнова: замечания по CRM", t)
        self.assertIn("- Олег Никитин: прислать акт · до 04.12", t)
        self.assertIn("- Посмотреть договор · без срока · для Анна Смирнова", t)
        self.assertIn("Передать презентацию · нет исполнителя · Склад, 19.11", t)
        self.assertNotIn("Своё", t)
        self.assertIn("- Анна Смирнова (партнёр): не виделись 40 дней", t)


class Weekly(unittest.TestCase):
    def test_sections(self):
        protos = [{"title": "Склад", "date": "2026-11-27", "decisions": [{"text": "Переезжаем в декабре"}],
                   "open": [{"text": "Кто звонит поставщику"}]},
                  {"title": "Давний", "date": "2026-11-01", "decisions": [{"text": "Старое решение"}], "open": []}]
        team = [{"name": "Павел Орлов", "text": "3 из 4 в срок", "total": 4}, {"name": "Никто", "text": "", "total": 0}]
        unowned = [{"what": "Передать презентацию", "why": "нет исполнителя", "meeting": "Склад", "date": "2026-11-27"},
                   {"what": "Смета", "why": "без срока", "meeting": "Склад", "date": "2026-11-27"}]
        t = R.weekly(BOARD, protos, "2026-11-25", "2026-12-01", unowned, team)
        self.assertTrue(t.startswith("# Отчёт за 25.11–01.12"))
        self.assertIn("## Сделано: 1\n- Отправить счёт · для Олег Никитин", t)
        self.assertIn("- Переезжаем в декабре (Склад, 27.11)", t)
        self.assertNotIn("Старое решение", t)
        self.assertIn("## Сдвинулось: мои сроки\n- Старое дело · срок был 20.11", t)
        self.assertIn("- Ирина Седова: выгрузка остатков · срок был 21.11", t)
        self.assertIn("- 1 моё дело просрочено больше недели", t)
        self.assertIn("- Передать презентацию · нет исполнителя · Склад, 27.11", t)
        self.assertNotIn("Смета ·", t)
        self.assertIn("- Кто звонит поставщику (Склад, 27.11)", t)
        self.assertIn("- Павел Орлов: 3 из 4 в срок", t)
        self.assertNotIn("Никто", t)

    def test_week_bounds(self):
        from datetime import date
        self.assertEqual(R.week_bounds(date(2026, 12, 4)), ("2026-11-28", "2026-12-04"))


if __name__ == "__main__":
    unittest.main()
