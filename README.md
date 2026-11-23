# Трекер привычек — MVP (серверная часть)

Python + FastAPI + SQLite + JWT. Пользователь регистрируется, создаёт привычки, отмечает выполнение за день и смотрит статистику (серии и процент за 7 и 30 дней).

## Состав репозитория

- `app.py` — серверная часть (API); `tests/` — автотесты;
- `Dockerfile`, `compose.yaml` — запуск в контейнере;
- `docs/` — веб-страница проекта (`index.html`, `style.css`, `script.js`); папка названа `docs`, чтобы её можно было опубликовать на GitHub Pages;
- `reports/` — отчёты по этапам курсовой (Word): `report-stage-1.docx`, `report-stage-2.docx`.

## Веб-страница

Откройте `docs/index.html` в браузере: сборка не нужна. Публикация: Settings → Pages → Deploy from a branch → `main`, папка `/docs`.

## Запуск без Docker

```bash
pip install -r requirements.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

База создаётся автоматически в `data/habits.db`. Документация и ручная проверка: http://127.0.0.1:8000/docs

Ключ подписи токенов задаётся переменной `SECRET_KEY` (не короче 32 символов). Если её нет, при каждом запуске генерируется случайный ключ, и токены перестают действовать после перезапуска.

## Запуск в Docker

```bash
cp .env.example .env        # впишите свой SECRET_KEY
docker compose up --build -d
docker compose ps           # статус должен стать healthy
```

## Тесты

```bash
pip install pytest
python -m pytest -v
```

## Основные адреса

| Метод и адрес | Назначение | Доступ |
|---|---|---|
| GET /health | Проверка API и БД | открытый |
| POST /auth/register, /auth/login | Регистрация и вход (JWT) | открытый |
| GET, POST /habits | Список и создание привычек | JWT |
| GET, PATCH, DELETE /habits/{id} | Чтение, изменение, удаление | JWT |
| PUT, DELETE /habits/{id}/checkins/{YYYY-MM-DD} | Поставить и снять отметку | JWT |
| GET /today | Привычки на сегодня | JWT |
| GET /habits/{id}/stats, GET /stats | Статистика | JWT |

Пример (токен берётся из ответа `/auth/login`):

```bash
curl -X POST http://127.0.0.1:8000/habits \
  -H "Authorization: Bearer <токен>" -H "content-type: application/json" \
  -d '{"name": "Читать 20 минут"}'
```
