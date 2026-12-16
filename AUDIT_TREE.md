# AUDIT_TREE — дерево проверенных мест

Обновлено: 2026-12-16. Машиночитаемый реестр содержит 74 узла со статусом `fixed`.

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
│   │       ├── _select_profile — заблокированные не ищут (2026-11-30)
│   │       └── _CANDIDATES — полная выдача по этапам, взаимные предпочтения и сроки повторных показов (2026-12-14)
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
│   │       ├── matching.py — проверка перед записью реакции (2026-11-30), повторная реакция после пропуска (2026-12-14)
│   │       └── es_sync.py  — outbox вместо прямых записей в ES (2026-11-29)
│   └── utilits/city.py — подтверждение города при создании и редактировании, центры из Photon и Open-Meteo, поиск по ID (2026-12-14)
└── scripts/check_audit_tree.py — валидатор реестра
```

## Исправления полного аудита — 2026-12-16

Новые узлы в `AUDIT_TREE.json`:

- `audit.tests.safe_database_target` — тесты принимают только локальную `tgdating_test` и используют изолированный конфиг.
- `audit.registry.shared_validation` — CLI и pytest используют общий валидатор схемы реестра.
- `audit.docker.secret_context` — Docker-контекст приложения исключает секретный конфиг и runtime-данные.
- `audit.migration.historical_schema_and_dependencies` — миграция использует схему источника и порядок зависимостей.
- `audit.scripts.import_path` — служебные скрипты корректно находят каталог приложения.
- `audit.backup.snapshot_manifest` — backup проверяется по связанному manifest того же снимка.
- `audit.restore.strict_sql` — restore выполняется с `ON_ERROR_STOP` и очищает временную БД.
- `audit.backup.compose_directory` — backup/restore используют абсолютный Compose-каталог проекта.
- `audit.deploy.single_tested_revision` — production переключается на точно протестированный SHA.
- `audit.deploy.operations_delegate` — ручная deploy-операция делегируется общему workflow с тестовым gate.
- `audit.seed.test_targets_only` — seed принимает только тестовую БД и индекс.
- `audit.notifications.failed_exit_status` — неуспешная рассылка возвращает ошибочный exit code.
- `audit.admin.private_chat_boundary` — административные карточки ограничены личным чатом.
- `audit.match.fallback_consent` — fallback мэтча содержит согласие и повторный вход.
- `audit.contacts.durable_recipient_delivery` — доставка контактов хранит состояние отдельно для каждого получателя.
- `audit.likes.duplicate_callback` — устаревшие реакции не продвигают очередь.
- `audit.complaints.missing_profiles` — жалобы обрабатывают отсутствие и конкурентное удаление анкет.
- `audit.send.telegram_limits_and_protection` — отправка соблюдает лимиты текста, альбомов и `protect_content`.
- `audit.remote_check.container_environment` — удалённая диагностика читает окружение внутри контейнера.
- `audit.payments.atomic_entitlement` — платёж и выдача права применяются одной транзакцией.
- `audit.payments.order_price_snapshot` — проверяется цена и валюта из заказа.
- `audit.payments.independent_auto_contracts` — auto-подписки учитываются независимо от последнего платежа.
- `audit.payments.refund_remaining_periods` — возврат пересчитывает оставшиеся оплаченные периоды.
- `audit.profile.atomic_media_and_delete` — сохранение анкеты и медиа атомарно, удаление полное.
- `audit.profile.step_and_upload_tokens` — FSM-кнопки и загрузка медиа защищены токенами шага.
- `audit.profile.anonymous_invoice` — pay-кнопка отправляется только внутри invoice.
- `audit.payment.rate_limit_bypass` — подтверждение платежа не отбрасывается общим rate limit.
- `audit.fsm.event_isolation` — параллельные события одного пользователя сериализуются.
- `audit.runtime.graceful_shutdown` — shutdown дожидается обработчиков и закрывает ресурсы.
- `audit.runtime.async_audit_io` — синхронный audit I/O вынесен из event loop.
- `audit.deepseek.assistant_json_only` — принимается только новое валидное assistant-сообщение в JSON.
- `audit.runtime.polling_readiness` — readiness зависит от состояния Telegram polling и worker.
- `audit.fsm.bounded_cache` — FSM-кэш ограничен TTL/LRU и размером.
- `audit.outbox.lease_and_recovery` — outbox восстанавливает lease и сверяет токены попыток.
- `audit.elasticsearch.current_projection` — ES alias и актуальность projection обрабатываются атомарно.
- `audit.likes.filter_before_limit` — входящие лайки фильтруются до `LIMIT`.
- `audit.blocks.directional_intent` — направления блокировок сохраняются независимо.

Каждая запись в `AUDIT_TREE.json` содержит: `id`, `status`, `path`, `symbol`, `fingerprint` (фраза, которая должна присутствовать в файле), `problem`, `fix`, `verified_at`, `tests`.
