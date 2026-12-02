# -*- coding: utf-8 -*-
"""Просьбы к сроку и один и тот же вопрос (core/inbound.py) на поддельной почте и чатах.
Запуск: python3 -m unittest discover -s tests"""
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "core"))

import inbound as I  # noqa: E402
import people as P  # noqa: E402

TUE = date(2026, 12, 1)   # вторник
NOW = datetime(2026, 12, 1, 20, 0)
ME = "ilya@example.com"


def due(text, base=TUE):
    r = I.due_of(text, base)
    return r and (r[0].isoformat(), r[1])


class Due(unittest.TestCase):
    def test_words_and_numbers(self):
        self.assertEqual(due("до пятницы"), ("2026-12-04", ""))
        self.assertEqual(due("до вторника"), ("2026-12-08", ""))           # во вторник «до вторника» значит следующий
        self.assertEqual(due("к 05.12"), ("2026-12-05", ""))
        self.assertEqual(due("до 15.01"), ("2027-01-15", ""))              # в декабре январь уже следующего года
        self.assertEqual(due("10 декабря"), ("2026-12-10", ""))
        self.assertEqual(due("завтра"), ("2026-12-02", ""))
        self.assertEqual(due("до конца недели"), ("2026-12-04", ""))
        self.assertEqual(due("на следующей неделе"), ("2026-12-07", ""))
        self.assertEqual(due("до конца месяца"), ("2026-12-31", ""))

    def test_time(self):
        self.assertEqual(due("сегодня до 18:00"), ("2026-12-01", "18:00"))
        self.assertEqual(due("до 15.00"), ("2026-12-01", "15:00"))
        self.assertEqual(due("к 05.12 до 12:00"), ("2026-12-05", "12:00"))

    def test_not_a_due(self):
        self.assertIsNone(due("договор от 12.03"))
        self.assertIsNone(due("версия 2.0"))
        self.assertIsNone(due("бюджет 1.5 млн"))
        self.assertIsNone(due("встречались 20.11"))                         # дата раньше письма
        self.assertEqual(due("версия 2.0 к 15.01"), ("2027-01-15", ""))     # «2.0» не мешает найти срок дальше

    def test_request_and_title(self):
        r = I.request_with_due("Павел, добрый день! Спасибо за встречу. Пришлите, пожалуйста, договор до пятницы.", TUE)
        self.assertEqual(r[1][0], date(2026, 12, 4))
        self.assertEqual(I.task_title(r[0]), "Прислать договор до пятницы")
        self.assertIsNone(I.request_with_due("Пришлю договор до пятницы.", TUE))   # обещание отправителя
        self.assertIsNone(I.request_with_due("Встреча прошла хорошо, до пятницы.", TUE))   # срок без просьбы
        self.assertEqual(I.task_title("Сможете сегодня до 18:00 скинуть цифры?"), "Сегодня до 18:00 скинуть цифры")
        self.assertEqual(I.task_title("Вы будете на сверке в среду?"), "Ответить: «Вы будете на сверке в среду?»")
        self.assertIsNone(I.request_with_due("Ты сегодня в офисе?", TUE))           # вопрос без срока не просьба к сроку
        self.assertEqual(I.request_with_due("Сможешь до среды прислать?", TUE)[1][0], date(2026, 12, 2))


def mail(frm, subject, body, at="2026-12-01T10:00+03:00", to=(ME,), **kw):
    return {"from": frm, "to": list(to), "cc": [], "subject": subject, "body": body, "received": at, "replied": False,
            "account": "Работа", **kw}


class Asks(unittest.TestCase):
    def setUp(self):
        ws = Path(tempfile.mkdtemp(prefix="brief-inb-"))
        self.book = P.Book(ws, "Илья Владельцев")
        self.book.new_person("Павел Орлов")["emails"] = ["orlov@example.com"]
        self.x = I.Inbound(self.book, [ME], NOW)
        self.sent = [{"from": ME, "to": ["sedova@example.com"], "subject": "Склад", "received": "2026-11-30T09:00+03:00"}]

    def items(self, inbox, tg=()):
        return {a["title"]: a for a in self.x.asks(inbox, self.sent, tg)}

    def test_mail(self):
        inbox = [
            mail('"Ирина Седова" <sedova@example.com>', "Склад", "Подтвердите, пожалуйста, участие до 03.12\n\nОт: Илья"),
            mail("Олег Никитин <nikitin@example.com>", "Смета", "Нужно подписать смету к 05.12.", replied=True),
            mail("Скидки <news@shop.example>", "Акция", "Закажите до пятницы! Отписаться от рассылки"),
            mail("Книги <shop@books.example>", "Акция", "Пришлите отзыв до пятницы"),
            mail("Сервис <service360@service360.example>", "Неделя", "Подтвердите участие до 03.12"),
            mail("Анна Смирнова <smirnova@example.com>", "Копия", "Пришлите отчёт завтра", to=["boss@example.com"]),
            mail("Анна Смирнова <smirnova@example.com>", "Старое", "Пришлите отчёт завтра", at="2026-11-10T10:00+03:00"),
        ]
        r = self.items(inbox)
        self.assertEqual(list(r), ["Подтвердить участие до 03.12"])
        a = r["Подтвердить участие до 03.12"]
        self.assertEqual((a["who"], a["due"], a["known"], a["to"], a["left"]), ("Ирина Седова", "2026-12-03", True, ["sedova@example.com"], 2))

    def test_answered_by_our_letter(self):
        inbox = [mail('"Ирина Седова" <sedova@example.com>', "Склад", "Подтвердите участие до 03.12", at="2026-11-29T10:00+03:00")]
        self.assertEqual(self.items(inbox), {})   # мы написали Седовой 30.11, после её письма

    def test_telegram(self):
        chat = {"chat": "Павел Орлов", "chat_id": 7, "type": "личный", "unread": 0, "messages": [
            {"at": "2026-11-30T12:00", "from": "Павел Орлов", "text": "Скинь цифры до среды"},
            {"at": "2026-11-30T12:05", "from": "я", "text": "Хорошо"},
            {"at": "2026-12-01T09:00", "from": "Павел Орлов", "text": "И ещё: подготовь смету к пятнице, пожалуйста"}]}
        r = self.items([], [chat])
        self.assertEqual(list(r), ["Подготовить смету к пятнице"])   # на просьбу про цифры уже ответили
        self.assertEqual(r["Подготовить смету к пятнице"]["via"], "tg")
        self.assertEqual(self.items([], [{**chat, "unread": 2}]), {})   # непрочитанный чат не читаем


EMAILS = {"Анна Смирнова": "smirnova@example.com", "Олег Никитин": "nikitin@example.com"}


class Same(unittest.TestCase):
    def q(self, who, text, at="2026-11-30T10:00"):
        return {"who": who, "person": who, "via": "mail", "text": text, "at": at, "email": EMAILS.get(who, "")}

    def test_groups(self):
        qs = [self.q("Анна Смирнова", "Когда будет счёт за декабрь по складу?"),
              self.q("Олег Никитин", "Подскажите, когда придёт счёт за декабрь по складу?", "2026-12-01T09:00"),
              self.q("Олег Никитин", "Когда будет счёт за декабрь по складу?"),       # тот же человек второй раз
              self.q("Павел Орлов", "Когда созвон по CRM?"),
              self.q("Ирина Седова", "Где лежит презентация для заказчика?")]
        g = I.same(qs)
        self.assertEqual(len(g), 1)
        self.assertEqual((g[0]["people"], len(g[0]["asked"])), (2, 3))
        self.assertEqual(I.emails_of(g[0]), ["smirnova@example.com", "nikitin@example.com"])
        self.assertEqual(I.same(qs, hide={g[0]["key"]: "2026-12-01"}), [])
        t = I.answer_all_text(g[0], "Илья Владельцев")
        self.assertTrue(t.startswith("Коллеги, добрый день!"))
        self.assertIn("[ваш ответ]", t)
        self.assertIn("- Анна Смирнова: «Когда будет счёт за декабрь по складу?»", I.delegate_text(g[0], "Ирина Седова", "Илья"))

    def test_one_thread_is_not_a_group(self):
        a, b = self.q("Анна Смирнова", "Какую задачу решаем для склада?"), self.q("Олег Никитин", "Какую задачу решаем для склада?")
        a["subject"], b["subject"] = "Склад", "RE: Склад"   # ответ внутри цитаты повторяет вопрос
        self.assertEqual(I.same([a, b]), [])
        b["subject"] = "Другая тема"
        self.assertEqual(len(I.same([a, b])), 1)

    def test_one_person_is_not_a_group(self):
        self.assertEqual(I.same([self.q("Анна Смирнова", "Когда будет счёт за декабрь?"),
                                 self.q("Анна Смирнова", "Когда будет счёт за декабрь?")]), [])


if __name__ == "__main__":
    unittest.main()
