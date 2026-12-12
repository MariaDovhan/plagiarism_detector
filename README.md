# Детектор плагіату академічних текстів

Клієнт-серверна десктопна система для виявлення запозичень в академічних текстах шляхом порівняння з локальним корпусом репозитарію **ELAKPI** (`https://ela.kpi.ua/`) за допомогою двох паралельних шляхів пошуку: **Winnowing** та **BM25+GST**.

## Архітектура та стек

- **Мова:** Python 3.12 (`>=3.10,<3.14`), залежності зафіксовані у `poetry.lock`.
- **Desktop-клієнт:** PySide6 (Qt), `QThread` для HTTP/файлових запитів і WebSocket-потоків.
- **Сервер:** FastAPI (модульний моноліт), `uvicorn` із підтримкою HTTPS/WSS.
- **Фонові обчислення:** `TaskManager` + `concurrent.futures.ProcessPoolExecutor` із паралельним виконанням обох шляхів пошуку.
- **База даних:** PostgreSQL 16 (таблиці `lexical_fingerprints`, `corpus_documents` із `TSVECTOR` + `GIN`-індексом) + Alembic міграції.
- **Об'єктне сховище:** MinIO (нормалізовані UTF-8 тексти документів корпусу, тексти перевірок, JSON-звіти).
- **Два шляхи пошуку:**
  - **Winnowing:** нормалізація + токенізація з позиціями, `k`-шингли (`k=5`), MurmurHash3 (64-bit), алгоритм Winnowing (`w=4`), потокенне вирівнювання меж збігу (100% покриття скопійованого фрагмента від першого до останнього слова з містком для 1–2 змінених слів).
  - **BM25+GST:** українсько-англійський стемінг + фільтрація стоп-слів, відбір кандидатів через PostgreSQL `tsvector` + `ts_rank_cd`, локалізація переставлених блоків через **RKR-GST** та пореченнєве порівняння за **Containment + Jaccard**.
- **Автентифікація:** короткоживучий JWT Access Token (у RAM клієнта) + Refresh Token з ротацією (у Windows Credential Manager через `keyring`) + Argon2id, підтвердження email через SMTP (у локальному Docker-стеку - Mailpit).

## Як запустити

### 1. Підготовка змінних середовища

Скопіюйте `.env.example` у `.env` та задайте надійний `JWT_SECRET_KEY`:

```powershell
Copy-Item .env.example .env
```

### 2. Встановлення залежностей (Poetry)

```powershell
poetry install
```

### 3. Генерація локальних TLS-сертифікатів (HTTPS / WSS)

```powershell
poetry run generate-certs
```

Сертифікати створюються в директорії `certs/`.

### 4. Запуск інфраструктури (PostgreSQL, MinIO, Mailpit)

```powershell
docker compose up -d
```

- PostgreSQL: `localhost:5433`
- MinIO API / Console: `localhost:9000` / `http://localhost:9001`
- Mailpit Web UI (перегляд листів підтвердження): `http://localhost:8025`

### 5. Застосування міграцій БД

```powershell
poetry run alembic upgrade head
```

### 6. Завантаження та індексація корпусу ELAKPI (єдиний уніфікований CLI)

За замовчуванням `sync-corpus` завантажує україномовні роботи 2022–2026 років (бакалаврські, магістерські, дисертації/автореферати, статті, матеріали конференцій), зберігає тексти в MinIO та формує представлення одразу для **обох шляхів пошуку** (`lexical_fingerprints` для Winnowing і `search_vector` для BM25+GST):

```powershell
# Первинне завантаження всього корпусу (із збереженням чекпоінта сторінки)
poetry run sync-corpus

# Інкрементальне оновлення корпусу (проходиться спочатку і додає лише нові/змінені роботи)
poetry run sync-corpus --reset-checkpoint
```

Додаткові корисні параметри `sync-corpus`:
- `--max-indexed N` — зупинитися після додавання `N` нових повнотекстових документів;
- `--year-from 2022 --year-to 2026 --lang uk` — налаштування фільтра за роками та мовою (`any` для всіх мов);
- `--mode full` — примусова переіндексація без пропуску за `lastModified` / `checksum`;
- `--url https://ela.kpi.ua/handle/123456789/XXXX` — точкова синхронізація конкретного документа ELAKPI;
- `--check-unavailable` — перевірка доступності раніше проіндексованих записів.

### 7. Запуск сервера та десктопного клієнта

У першому терміналі запустіть сервер:

```powershell
poetry run run-server
```

У другому терміналі запустіть десктопний клієнт:

```powershell
poetry run run-client
```

## Основні маршрути API

- `POST /api/v1/auth/register` — реєстрація, надсилання листа підтвердження, авто-вхід (Access + Refresh токени).
- `POST /api/v1/auth/login`, `POST /api/v1/auth/refresh`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/me`
- `GET /api/v1/auth/verify-email?token=...`, `POST /api/v1/auth/verify-email`, `POST /api/v1/auth/resend-verification`
- `POST /api/v1/files/extract` — витягування тексту з `.txt`, `.docx`, `.pdf` (до 50 МБ).
- `POST /api/v1/checks` — запуск перевірки (потрібна підтверджена пошта; ліміт до 3 одночасних активних перевірок).
- `GET /api/v1/checks`, `GET /api/v1/checks/{check_id}`, `PATCH /api/v1/checks/{check_id}`, `DELETE /api/v1/checks/{check_id}`
- `GET /api/v1/checks/{check_id}/report` — повний звіт перевірки.
- `GET /api/v1/health`, `GET /api/v1/corpus/status`
- `WS /ws/checks?token=...` — оперативні оновлення статусу й прогресу для всіх активних перевірок користувача.
