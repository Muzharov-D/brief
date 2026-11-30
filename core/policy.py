# -*- coding: utf-8 -*-
"""Политика компании: что Огоньку разрешено на этом компьютере. Её задаёт компания (ИТ, ИБ), а не пользователь.

Где лежит (берётся первый найденный файл):
  Mac:     /Library/Application Support/Ogonyok/policy.json   (меняет только администратор)
  Windows: %ProgramData%\\Ogonyok\\policy.json                 (меняет только администратор)
  BRIEF_POLICY                                      путь из переменной окружения (тесты, пилот без администратора)
  ~/.brief/policy.json                              для пилота без администратора
Системный файл всегда главнее: переменной окружения его не подменить.
Нет файла: действует обычный личный режим, ограничений сверх настроек владельца нет.

Поля (все необязательные), пример: templates/policy.example.json, описание: docs/Политика компании.md
  sources.allow / sources.deny   какие источники можно подключать: возможность (mail, tg…) или коннектор (bitrix24…)
  data.hide                      регулярные выражения: письма, сообщения, встречи и задачи с такими словами
                                 агент не видит (например «строго конфиденциально», домен отдела кадров)
  actions                        что агент делает сам ("auto"), только после подтверждения владельца ("confirm")
                                 или не делает никогда ("deny"): ключи "tasks add", "draft", "tg notify"…, "default"
  notify.telegram / notify.computer / notify.miniapp   куда можно присылать сообщения
  models.allow                   какие модели можно: claude, codex, openai, ollama, local
  models.internal                адреса моделей внутри компании (начало адреса): они считаются внутренними
  models.mask                    обезличивать данные: "external" (для внешних моделей), "always", "never"
  mask.names / mask.contacts / mask.numbers / mask.words   что именно обезличивать
"""
import json
import os
import re
import sys
from pathlib import Path

MODES = ("auto", "confirm", "deny")
LOCAL_HOSTS = re.compile(r"^https?://(localhost|127\.\d+\.\d+\.\d+|\[::1\])(:\d+)?(/|$)", re.I)


def system_path():
    """Путь задан в коде, а не переменной окружения: иначе его подменил бы сам сотрудник."""
    if sys.platform == "darwin":
        return Path("/Library/Application Support/Ogonyok/policy.json")
    if os.name == "nt":  # ProgramData системная, её не переопределяют при входе пользователя
        return Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Ogonyok" / "policy.json"
    return None


def locations(home):
    """Системная политика (её ставит администратор) первой: сотрудник не подменит её своей переменной окружения."""
    out = []
    sp = system_path()
    if sp:
        out.append(sp)
    if os.environ.get("BRIEF_POLICY"):
        out.append(Path(os.environ["BRIEF_POLICY"]))
    out.append(Path(home) / "policy.json")
    return out


class Policy:
    def __init__(self, home):
        self.path, self.data, self.error = None, {}, ""
        for f in locations(home):
            if f.is_file():
                self.path = f
                try:
                    self.data = json.loads(f.read_text(encoding="utf-8"))
                    if not isinstance(self.data, dict):
                        raise ValueError("ожидался объект JSON")
                except (OSError, ValueError) as e:
                    # испорченная политика не должна молча открывать всё: закрываем действия и внешние модели
                    self.error = f"политика {f} не читается: {e}"
                    self.data = {"actions": {"default": "deny"}, "models": {"allow": ["local", "ollama"], "mask": "always"},
                                 "notify": {"telegram": False, "miniapp": False}}
                break
        self.hide = []
        for rx in (self.data.get("data") or {}).get("hide") or []:
            try:
                self.hide.append(re.compile(rx, re.I))
            except re.error:
                self.error = self.error or f"в data.hide неверное выражение: {rx}"

    @property
    def active(self):
        return self.path is not None

    @property
    def managed(self):
        """Политика из системной папки: её не поменять без прав администратора."""
        sp = system_path()
        return self.active and sp is not None and self.path == sp

    @property
    def organization(self):
        return self.data.get("organization") or ""

    # ---------- источники ----------

    def source_allowed(self, cap, cid):
        s = self.data.get("sources") or {}
        deny, allow = set(s.get("deny") or []), s.get("allow")
        if cap in deny or cid in deny:
            return False
        if allow is not None and cap not in allow and cid not in allow:
            return False
        return True

    # ---------- действия ----------

    def action(self, cap, sub):
        a = self.data.get("actions") or {}
        for k in (f"{cap} {sub}".strip(), cap, "default"):
            if k in a:
                return a[k] if a[k] in MODES else "deny"
        return "auto"

    # ---------- уведомления ----------

    def notify_allowed(self, channel):
        return (self.data.get("notify") or {}).get(channel, True) is not False

    # ---------- модели ----------

    def external(self, rt):
        kind = (rt or {}).get("kind")
        if kind in ("claude", "codex"):
            return True
        url = str((rt or {}).get("base_url") or "")
        if kind == "ollama" and not url:
            return False
        if not url or LOCAL_HOSTS.match(url):
            return False
        return not any(url.startswith(x) for x in (self.data.get("models") or {}).get("internal") or [])

    def model_allowed(self, rt):
        allow = (self.data.get("models") or {}).get("allow")
        return allow is None or (rt or {}).get("kind") in allow

    def mask_needed(self, rt):
        mode = (self.data.get("models") or {}).get("mask", "never")
        return mode == "always" or (mode == "external" and self.external(rt))

    def mask_cfg(self):
        m = self.data.get("mask") or {}
        return {"names": m.get("names", True), "contacts": m.get("contacts", True), "numbers": m.get("numbers", True),
                "words": [w for w in m.get("words") or [] if isinstance(w, str) and w.strip()]}

    # ---------- данные ----------

    def filter(self, out):
        """Скрыть из ответа коннектора записи, где встречается запрещённое (data.hide). Возвращает (текст, сколько скрыто).
        Работает по JSON: убирает целиком письмо, сообщение, встречу или задачу, а не вырезает слово."""
        if not self.hide or not out.strip():
            return out, 0
        try:
            data = json.loads(out)
        except ValueError:
            lines = out.splitlines()
            keep = [x for x in lines if not any(r.search(x) for r in self.hide)]
            return "\n".join(keep), len(lines) - len(keep)
        n = [0]

        def bad(v):
            if isinstance(v, str):
                return any(r.search(v) for r in self.hide)
            if isinstance(v, dict):
                return any(bad(x) for x in v.values())
            if isinstance(v, list):
                return any(bad(x) for x in v)
            return False

        def walk(v):
            if isinstance(v, list):
                kept = []
                for x in v:
                    if isinstance(x, (dict, str)) and bad(x):
                        n[0] += 1
                    else:
                        kept.append(walk(x))
                return kept
            if isinstance(v, dict):
                return {k: walk(x) for k, x in v.items()}
            return v

        data = walk(data)
        if n[0] and isinstance(data, dict):
            data["скрыто_политикой"] = n[0]
        return json.dumps(data, ensure_ascii=False, indent=1), n[0]

    def summary(self):
        if not self.active:
            return "политики компании нет: личный режим"
        who = f" ({self.organization})" if self.organization else ""
        return f"политика компании{who}: {self.path}" + (" (меняет администратор)" if self.managed else "") + \
            (f"; ОШИБКА: {self.error}" if self.error else "")
