# approval-service

MVP backend-сервиса для согласования контента перед публикацией. Сервис
изолирует заявки по workspace, поддерживает идемпотентные изменения, фиксирует
аудит и создаёт transactional outbox-события.

## Быстрый запуск

Требуется Docker Desktop с Docker Compose.

```bash
docker compose up --build
```

После запуска:

- API: `http://localhost:8000`;
- OpenAPI UI: `http://localhost:8000/docs`;
- liveness: `GET http://localhost:8000/health`;
- readiness: `GET http://localhost:8000/ready`.

Миграции Alembic применяются контейнером API перед стартом Uvicorn.

Остановка:

```bash
docker compose down
```

## Auth-заглушка

Каждый бизнес-запрос передаёт три заголовка:

```http
X-Workspace-Id: ws_123
X-User-Id: usr_1
X-Actions: approval:read,approval:create,approval:cancel
```

Доступные действия:

| Действие | Назначение |
|---|---|
| `approval:read` | список и чтение заявок |
| `approval:create` | создание заявки |
| `approval:decide` | approve/reject назначенным reviewer |
| `approval:cancel` | cancel автором или назначенным reviewer |

Workspace в заголовке должен совпадать с workspace в URL. Рекомендуемые
профили: автор получает read/create/cancel, reviewer — read/decide/cancel.

## Идемпотентность

Для каждого POST обязателен заголовок:

```http
Idempotency-Key: client-operation-001
```

Повтор того же запроса возвращает сохранённый ответ и заголовок
`Idempotent-Replayed: true`. Использование того же ключа с другим payload
возвращает `409 Conflict`.

## Пример

```bash
curl -X POST http://localhost:8000/api/v1/workspaces/ws_123/approval-requests \
  -H "Content-Type: application/json" \
  -H "X-Workspace-Id: ws_123" \
  -H "X-User-Id: usr_author" \
  -H "X-Actions: approval:read,approval:create,approval:cancel" \
  -H "Idempotency-Key: create-001" \
  -d '{
    "sourceType": "publication",
    "sourceId": "pub_123",
    "title": "Instagram reel draft",
    "description": "Needs final approval",
    "reviewerUserIds": ["usr_reviewer"]
  }'
```

## Тесты и проверки

На запущенной базе:

```bash
docker compose run --rm api pytest
docker compose run --rm api ruff check src tests migrations
docker compose run --rm api mypy
```

Тесты используют отдельную базу `approval_test` и очищают только её таблицы.
Основная локальная база `approval` тестовым прогоном не изменяется. Обе базы
создаются автоматически при первой инициализации PostgreSQL volume.

## Postman

Для ручного acceptance-прогона импортируйте:

- `postman/approval-service.postman_collection.json`;
- `postman/local.postman_environment.json`.

Выберите environment `approval-service local`, запустите сервис через
`docker compose up --build`, затем выполните collection целиком в Collection
Runner по порядку. Collection самостоятельно генерирует idempotency keys,
сохраняет IDs созданных заявок и проверяет HTTP-статусы, ответы, permissions,
workspace-изоляцию и запрет перехода между финальными состояниями.

Тот же набор можно запустить без GUI при установленном Node.js:

```bash
npx --yes newman run postman/approval-service.postman_collection.json \
  -e postman/local.postman_environment.json
```

## Локальный запуск без контейнера API

При работающем PostgreSQL из Compose:

```bash
uv sync --extra dev --locked
uv run alembic upgrade head
uv run uvicorn approval_service.main:app --reload
```

Конфигурация берётся из переменных окружения или `.env`; пример находится в
`.env.example`.

## Основные решения

Архитектура и компромиссы описаны в [DESIGN.md](DESIGN.md). Рабочий план
реализации находится в [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md).
