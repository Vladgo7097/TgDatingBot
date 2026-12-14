# AUDIT_TREE — дерево проверенных мест

Машиночитаемая версия: `AUDIT_TREE.json`. Проверка: `python scripts/check_audit_tree.py`.

## Правило для ИИ

1. Перед тем как сообщить об ошибке или исправить её — загляни в `AUDIT_TREE.json`.
2. Если для файла/символа есть узел со `status: "fixed"` и его `fingerprint` находится в коде — **не исправляй повторно** и не выдавай это за новую находку.
3. Если `fingerprint` не находится — код изменился: перепроверь место, обнови `fingerprint` или убери узел.
4. После каждого нового исправления добавь узел со `status: "fixed"`, точной строкой из кода (`fingerprint`), датой и тестом.
5. Команда проверки должна возвращать `OK` перед сдачей изменений.

```
TgDatingBot/
├── app/
│   ├── store/
│   │   ├── reports.py — почасовая динамика в дни перевода часов в Киеве (2026-12-14)
│   │   ├── repositories.py
│   │   │   ├── SwipesRepository.incoming_like_candidates — fixed (2026-11-30)
│   │   │   ├── ComplaintsRepository.claim_next          — fixed (2026-11-29)
│   │   │   └── ComplaintsRepository.get_by_admin_message_id — fixed (ответ по admin_id, 2026-11-30)
│   │   └── elastic/matcher.py
│   │       ├── find_next_profile — fixed (забаненные не ищут, 2026-11-30)
│   │       └── _fetch_candidates — fixed (search_after, 2026-11-29)
│   ├── telegram/
│   │   ├── admin/handlers/
│   │   │   ├── reports.py — повторная отправка ежедневного отчёта после сбоя (2026-12-14)
│   │   │   ├── support.py  — reply не перехватывает FSM; skip-колбэк не перехватывается (2026-11-30)
│   │   │   └── admins.py   — refund anon снимает is_anonymous (2026-11-30)
│   │   ├── user/handlers/
│   │   │   ├── about.py        — не перехватывает отмену анкеты (2026-11-30)
│   │   │   ├── complaints.py   — кнопки меню не становятся жалобой (2026-11-30)
│   │   │   ├── likes.py        — забаненные не видят очередь лайков (2026-11-30)
│   │   │   ├── profile.py      — FSM удаляется только для своего user_id; правка не снимает бан (2026-11-30); город сохраняется в FSM (2026-11-29)
│   │   │   ├── start.py        — docs через entities (2026-11-29); владелец — бесплатная анонимная публикация (2026-11-30)
│   │   │   ├── subscription.py — идемпотентность Stars-платежа (2026-11-29)
│   │   │   ├── search.py/likes.py — кастомные эмодзи действий (2026-11-30)
│   │   │   └── profile.py (keyboards) — кастомные эмодзи сценариев и семьи (2026-12-01)
│   │   └── utilits/
│   │       ├── matching.py — забаненный не может свайпать; свайп не коммитится при отказе (2026-11-30)
│   │       └── es_sync.py  — outbox вместо прямых записей в ES (2026-11-29)
│   └── utilits/city.py — Photon для координат, Open-Meteo для названий городов (2026-11-30)
└── scripts/check_audit_tree.py — валидатор реестра
```

Каждая запись в `AUDIT_TREE.json` содержит: `id`, `status`, `path`, `symbol`, `fingerprint` (фраза, которая должна присутствовать в файле), `problem`, `fix`, `verified_at`, `tests`.
