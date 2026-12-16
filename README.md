# TgDatingBot

Telegram-бот знакомств на Python: создание и модерация анкет, поиск людей, лайки и мэтчи, жалобы, поддержка, рассылки, платная подписка и анонимная публикация через Telegram Stars. Другие способы оплаты не поддерживаются.

## Возможности

- регистрация и пошаговое создание анкеты;
- загрузка фотографий и видео;
- редактирование, отключение и повторная модерация анкеты;
- поиск анкет с учётом пола, возраста и ближайших городов;
- лайки, дизлайки, взаимные мэтчи и обмен контактами;
- бесплатный дневной лимит просмотров и подписки на 3, 7 или 30 дней;
- платная анонимная публикация анкеты;
- жалобы на сервис и отдельные анкеты;
- панель администратора: модерация, блокировки, ответы поддержки, управление администраторами, рассылки и цены подписок;
- индексация анкет и подбор кандидатов через Elasticsearch;
- хранение основных данных в PostgreSQL.

## Технологии

- Python 3.12;
- aiogram 3;
- SQLAlchemy 2, PostgreSQL 16 и psycopg 3;
- Elasticsearch 8;
- aiohttp;
- Docker Compose.

## Структура проекта

```text
.
├── app/
│   ├── assets/              # статические изображения и видео бота
│   ├── scripts/             # служебные скрипты и тестовые данные
│   ├── store/               # модели, репозитории, PostgreSQL и Elasticsearch
│   ├── telegram/            # пользовательские и административные сценарии
│   ├── utilits/             # геокодирование и работа с городами
│   ├── config.py            # загрузка локального config.json
│   ├── main.py              # точка входа
│   └── requirements.txt
└── docker-compose.yml
```

## Быстрый запуск через Docker Compose

1. Создайте бота через [BotFather](https://t.me/BotFather) и получите токен.
2. Скопируйте пример конфигурации:

   ```powershell
   Copy-Item app/config.example.json app/config.json
   ```

   В Linux/macOS:

   ```bash
   cp app/config.example.json app/config.json
   ```

3. Заполните обязательные параметры в `app/config.json`: как минимум `bot_token`, `list_admin_user_id`, `database_url`, `downloads_path`, `elastic_url` и `elastic_index`. `db_path` нужен только для одноразового переноса старых данных из SQLite.
4. Запустите сервисы:

   ```bash
   docker compose up --build -d
   ```

5. Посмотрите журналы приложения:

   ```bash
   docker compose logs -f app
   ```

Остановить проект можно командой `docker compose down`. Данные сохраняются в Docker volume'ах `pgdata` (PostgreSQL) и `esdata` (Elasticsearch). Перенос старых данных из SQLite: `python app/scripts/migrate_sqlite_to_postgres.py` (выполнять один раз, на пустой базе).

> В `docker-compose.yml` используется `network_mode: host`. На Linux Elasticsearch доступен приложению по адресу `http://localhost:9200`. При запуске через Docker Desktop убедитесь, что host networking поддерживается и включён.

## Локальный запуск

Нужны Python 3.12, PostgreSQL 16 и Elasticsearch 8.x. Поднять можно через `docker compose up -d postgres elasticsearch`.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r app/requirements.txt
Copy-Item app/config.example.json app/config.json
$env:BASE_PATH = "$(Resolve-Path app)\"
python app/main.py
```

Elasticsearch можно поднять отдельно:

```bash
docker compose up -d elasticsearch
```

## Конфигурация

Приложение читает JSON-файл `${BASE_PATH}config.json`. В контейнере `BASE_PATH` уже установлен в `/usr/src/app/`; при локальном запуске он должен указывать на каталог `app` и оканчиваться разделителем пути.

| Параметр | Назначение |
| --- | --- |
| `bot_token` | Секретный токен Telegram-бота |
| `list_admin_user_id` | Список Telegram ID главных администраторов |
| `database_url` | URL PostgreSQL, например `postgresql+psycopg://tgdating:tgdating@127.0.0.1:5432/tgdating` (можно переопределить переменной `DATABASE_URL`) |
| `db_path` | Путь к старой SQLite-базе для одноразового переноса |
| `downloads_path` | Каталог загруженных медиа относительно `BASE_PATH` |
| `free_view_limit` | Дневной лимит анкет без подписки |
| `subscription_price_3_days` | Цена подписки на 3 дня в Telegram Stars |
| `subscription_price_7_days` | Цена подписки на 7 дней в Telegram Stars |
| `subscription_price_30_days` | Цена подписки на 30 дней в Telegram Stars |
| `anonymous_profile_price` | Цена анонимной публикации в Telegram Stars |
| `nominatim_user_agent` | Идентификатор приложения для Nominatim |
| `elastic_url` | URL Elasticsearch |
| `elastic_index` | Имя индекса анкет |

## Команды администратора

- `/admin` — открыть панель администратора;
- `/moderate` — получить следующую анкету на модерацию;
- `/support` — получить следующее обращение;
- `/addadmin` и `/deladmin` — добавить или удалить администратора через Telegram-контакт;
- `/setadminlevel <user_id> <0|1>` — изменить уровень доступа;
- `/setprice <3|7|30> <цена_в_звёздах>` — изменить цену тарифа.

ID владельцев из `list_admin_user_id` имеют уровень супер-администратора. Не публикуйте этот список без необходимости.

## Безопасность данных

- `app/config.json` предназначен только для локальных секретов и исключён из Git;
- Данные PostgreSQL (volume `pgdata`), загруженные пользовательские медиа и журналы также исключены из Git, поскольку могут содержать персональные данные;
- в репозиторий следует добавлять только шаблоны конфигурации с пустыми значениями секретов;
- если токен или пароль когда-либо попал в коммит, одного удаления файла недостаточно: секрет нужно немедленно перевыпустить и затем очистить историю Git;
- перед публикацией изменений рекомендуется проверить индекс командой `git diff --cached` и запустить специализированный сканер секретов, например Gitleaks.

Не передавайте `config.json`, бэкапы PostgreSQL, содержимое каталогов `downloads` и `log` третьим лицам.

## Тесты

```powershell
pip install -r requirements-dev.txt
pytest -q
```

Тесты работы с базой запускаются отдельно, когда PostgreSQL поднят:

```powershell
$env:RUN_DB_TESTS = "1"
pytest -q
```

## Метрики

При запуске бота поднимается локальный эндпоинт `http://127.0.0.1:9091/metrics` в формате Prometheus: счётчики из БД, очередь модерации, задачи outbox и число активных FSM-состояний.

Для проверки готовности используется `http://127.0.0.1:9091/ready`: HTTP 200 означает готовый Telegram polling, HTTP 503 — запуск или остановку. Workflow deploy проверяет этот endpoint после тестирования и сборки конкретного SHA; ручной deploy через server-ops делегируется тому же workflow на `main` и использует общую очередь production-деплоев.

## ИИ-проверка жалоб через DeepSeek (браузер на сервере)

Воркер читает жалобы на анкеты из очереди `Complaint.ai_status`, открывает DeepSeek в постоянном профиле Chromium и отправляет туда текст жалобы и профиль. Вердикт сохраняется в БД, админы получают сообщение с кнопками «Бан по жалобе» / «Отклонить жалобу». Решение всегда остаётся за человеком.

Подготовка на сервере:

1. Установить зависимости: `pip install -r app/requirements.txt` (в образе Docker это уже делает `playwright install --with-deps chromium`).
2. **Один раз** авторизоваться в DeepSeek вручную: `python app/scripts/deepseek_login.py`. В открывшемся окне войти в аккаунт и закрыть браузер — профиль сохранится в `app/deepseek-profile/`.
3. Включить флаг одним из способов: переменная `DEEPSEEK_ENABLED=true` в `.env` рядом с `docker-compose.yml` или `"deepseek_enabled": true` в `app/config.json` (если файла нет, бот возьмёт `config.example.json`). На время настройки оставьте `false`.
4. Перезапустить бота. Воркер запускается автоматически вместе с ботом.

Важно: использовать личный аккаунт DeepSeek через автоматизацию может нарушать условия сервиса; проверь допустимость такой схемы. Профиль браузера содержит сессию — не публикуй его и не добавляй в git (уже в `.gitignore`).

## Резервные копии

```powershell
python app/scripts/backup_db.py
```

Скрипт сохраняет сжатый `pg_dump` и соседний `.sql.gz.manifest.json` в каталог `backups/` и удаляет пары старше 7 дней. Manifest содержит контрольную сумму SQL и состав таблиц/столбцов с количеством строк из того же дампа. Каталог `backups/` исключён из Git. Для cron используйте абсолютный путь к Python и скрипту: каталог проекта для Docker Compose скрипт определяет сам.

Проверка восстановления выполняется отдельной явной командой:

```powershell
python app/scripts/restore_test.py backups/tgdating_YYYYMMDD_HHMMSS_microseconds.sql.gz
```

Проверка требует manifest рядом с дампом, создаёт уникальную временную БД и удаляет её после проверки. Все SQL-ошибки прерывают восстановление; состав восстановленной схемы и количество строк сравниваются со snapshot manifest, без чтения текущей рабочей БД. Старые дампы без manifest остаются пригодны для ручного восстановления, но эта проверка их не принимает.
