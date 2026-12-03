# Ручные команды

Справочник по всем CLI-скриптам в `scripts/`. Все скрипты используют пакет `score_predictor`,
поэтому требуется `pip install -e .` в текущем окружении.

## Содержание

- [Подготовка окружения](#подготовка-окружения)
- [Локальный прогноз dev](#локальный-прогноз-dev)
- [Тестовая БД: создание и пересоздание](#тестовая-бд-создание-и-пересоздание)
- [Backfill истории матчей](#backfill-истории-матчей)
- [Управление банкроллом](#управление-банкроллом)
- [Ежедневный пайплайн вручную](#ежедневный-пайплайн-вручную)
- [Типовые сценарии](#типовые-сценарии)

---

## Подготовка окружения

### Один раз

```bash
pip install -e .
```

### Назначение окружений

| Окружение | База | Состояние |
|-----------|------|-----------|
| dev | локальная `DbScore_test` | используется для консольного прогноза |
| test | `DbScore` | зарезервирована для будущей настройки |
| prod | отдельная база | пока не настроена в рамках этого разделения |

Старые скрипты по умолчанию читают `.env` и переключаются на `.env.test` через `--test` или `SCORE_ENV=test`, где это поддерживается. Разделы после запуска dev описывают эти исторические режимы. Их команды рассчитаны на отдельно настроенные окружения.

---

## Локальный прогноз dev

Установите зависимости из `requirements.txt` и пакет командой `pip install -e .`. Для запуска нужны существующая локальная PostgreSQL-база `DbScore_test` и сохранённая модель Glicko Random Forest в файле `Trained models/Trained modelsrandom_forest_20260304_201754.pkl`.

Скрипт подключается к `127.0.0.1:5432` как `postgres`. При необходимости задайте `SCORE_DEV_DB_USER` и `SCORE_DEV_DB_PORT` в том же сеансе PowerShell. Если PostgreSQL запрашивает пароль, введите пароль локального пользователя через скрытый запрос. Если `SCORE_DEV_DB_PASSWORD` уже задана или настроен стандартный файл паролей PostgreSQL, пропустите этот блок.

```powershell
$scoreDevPassword = Read-Host 'Пароль локальной PostgreSQL' -AsSecureString
$env:SCORE_DEV_DB_PASSWORD = [System.Net.NetworkCredential]::new('', $scoreDevPassword).Password
```

Перед запуском установите UTF-8 для вывода Python и PowerShell. Это нужно для кириллицы и символов в прогнозе, в том числе при перенаправлении вывода.

```powershell
$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
py scripts/dev_predict.py
```

`SCORE_DEV_DB_HOST` принимает `127.0.0.1` или `localhost`, а `SCORE_DEV_DB_NAME` допускает только `DbScore_test`. Dev использует эти параметры независимо от `SCORE_ENV` и файлов `.env` и `.env.test`.

Скрипт выбирает последнюю календарную дату из `matches.start_match` по Москве и пересчитывает прогноз для каждого матча этого дня, включая сыгранные матчи и матчи с сохранённым прогнозом. Подключение открывается в режиме чтения. Сообщение с прогнозами выводится в stdout, журнал работы в stderr. Для запуска достаточно локальной БД и модели. Токены Telegram, VK и sstats не требуются.

---

## Тестовая БД: создание и пересоздание

Историческая справка для старого тестового режима. Выполняйте команды этого раздела только с конфигурацией для отдельной базы, выделенной для переинициализации. Для dev используйте существующую `DbScore_test` как есть.

### `scripts/init_test_db.py`

Создаёт заданную в конфигурации базу PostgreSQL и применяет ORM-схему. Требует `SCORE_ENV=test`.

```bash
# Первичное создание
SCORE_ENV=test py scripts/init_test_db.py

# Пересоздать таблицы bankroll-цикла (transactions, bets, enum transactiontype)
# Нужно, когда меняется схема банкролла во время разработки.
SCORE_ENV=test py scripts/init_test_db.py --recreate-bankroll-tables
```

Идемпотентен — повторный запуск без флага не удаляет данные.

---

## Backfill истории матчей

### `scripts/backfill_history.py`

Прогоняет `sync_matches_for_date(day)` по каждому дню диапазона. Заполняет в БД всё,
что нужно для обучения модели:

- `start_match`, `season`, команды
- `home_goals`, `away_goals`, `winner`
- `psch`, `pscd`, `psca` — closing odds из sstats
- 6 полей glicko (рейтинги на момент до матча)

Идемпотентен. Upsert по `match_api_id` — повторный запуск обновляет существующие
матчи, не создаёт дубли.

```bash
# Прод
py scripts/backfill_history.py --from 2024-08-01 --to 2025-05-31

# Тест
py scripts/backfill_history.py --from 2026-05-15 --to 2026-05-18 --test

# Ускоренный (по умолчанию sleep между днями 1.5 сек)
py scripts/backfill_history.py --from 2024-08-01 --to 2025-06-01 --sleep 0.5
```

**Параметры:**

| Флаг | Описание | Дефолт |
|------|----------|--------|
| `--from YYYY-MM-DD` | первый день, включительно | required |
| `--to YYYY-MM-DD`   | последний день, включительно | required |
| `--sleep SECONDS`   | пауза между днями (rate-limit API) | 1.5 |
| `--test`            | работать с тестовой БД | off |

**Прерывание (Ctrl-C):** уже закоммиченные дни остаются в БД, можно продолжить с дня,
на котором остановился. Список упавших дней показывается в summary.

---

## Управление банкроллом

### Депозит

```bash
# Тест
py scripts/manual_run.py deposit --amount 100000 --test

# Прод
py scripts/manual_run.py deposit --amount 100000
```

Создаёт транзакцию `type=deposit, bet_id=NULL, amount=N`. Баланс = `SUM(transactions.amount)`.

### Проверить баланс

Через psql:

```sql
SELECT SUM(amount) AS balance FROM transactions;
```

Или (детальный лог):

```sql
SELECT id, date_time, type, amount, bet_id FROM transactions ORDER BY id;
```

---

## Ежедневный пайплайн вручную

### `scripts/manual_run.py`

Все шаги, которые в проде делает APScheduler. Полезно для отладки и точечных перезапусков.

```bash
py scripts/manual_run.py <command> --date YYYY-MM-DD [--test]
```

| Команда   | Что делает |
|-----------|------------|
| `sync`    | sstats API → upsert матчей за дату в БД (`sync_matches_for_date`) |
| `predict` | прогнать модели на матчах за дату, записать `predicted_score` и `predict_proba` |
| `bets`    | поставить Kelly-ставки на матчи за дату; списать с банкролла |
| `settle`  | обновить `bet_result` и `bet_profit` для завершённых матчей; зачислить выигрыши |
| `daily`   | сформировать и отправить дневной отчёт в Telegram (+ VK, если не `--test`) |
| `weekly`  | еженедельный отчёт |
| `full`    | `sync → predict → bets → settle(вчера) → daily` — одной командой |
| `deposit` | см. предыдущий раздел; для него `--date` не нужен, нужен `--amount` |

**Примеры:**

```bash
# Полный цикл на тестовой БД для 22 июня 2026
py scripts/manual_run.py full --date 2026-06-22 --test

# Только синхронизация матчей на сегодня (без ставок)
py scripts/manual_run.py sync --date 2026-06-23

# Settle, если бот вчера не успел
py scripts/manual_run.py settle --date 2026-06-22
```

Без `--test` команды используют базу из `.env`. В этом режиме `daily` отправляет пост в настроенные Telegram-канал и VK-группу.

---

## Типовые сценарии

Исторические примеры ниже используют старые настройки. Для сценариев со сбросом или инициализацией таблиц нужна отдельная база.

### A. Подготовить тестовую БД с нуля и прогнать полный цикл

```bash
# 1) Создать БД и схему
SCORE_ENV=test py scripts/init_test_db.py

# 2) Депозит
py scripts/manual_run.py deposit --amount 100000 --test

# 3) Загрузить исторические матчи (например, май 2026)
py scripts/backfill_history.py --from 2026-05-01 --to 2026-05-31 --test --sleep 0.5

# 4) Прогнать полный цикл на конкретную дату с матчами
py scripts/manual_run.py full --date 2026-05-17 --test

# 5) Проверить баланс / транзакции (psql)
psql -d legacy_test_db -c "SELECT id, type, amount, bet_id FROM transactions ORDER BY id"
```

### B. Заполнить прод-БД историей для обучения модели

```bash
# Один сезон РПЛ
py scripts/backfill_history.py --from 2024-07-20 --to 2025-05-31

# Несколько сезонов
py scripts/backfill_history.py --from 2022-07-01 --to 2025-05-31 --sleep 1.0
```

После этого можно запускать эксперименты из [src/score_predictor/ml/experiments/](../src/score_predictor/ml/experiments/) — они читают из БД по cutoff-дате.

### C. Отладить новую модель/фичу в изоляции

```bash
# 1) Сбросить bankroll-таблицы (схема могла поменяться)
SCORE_ENV=test py scripts/init_test_db.py --recreate-bankroll-tables

# 2) Депозит и backfill истории, если нужно
py scripts/manual_run.py deposit --amount 100000 --test
py scripts/backfill_history.py --from 2026-05-01 --to 2026-05-31 --test

# 3) Прогнать predict + bets + settle на тестовых матчах
py scripts/manual_run.py predict --date 2026-05-17 --test
py scripts/manual_run.py bets    --date 2026-05-17 --test
py scripts/manual_run.py settle  --date 2026-05-17 --test
```

### D. Перезалить конкретный «дырявый» день

Бот падал в день матча → данные неполные. Перезапустить sync вручную:

```bash
py scripts/manual_run.py sync --date 2026-06-15
```

`sync_matches_for_date` идемпотентен — upsert обновит существующие записи
(закрывающие коэффициенты, голы, winner).

### E. Сезонный пересчёт после фикса

После, например, фикса `_apply_odds_to_match` (или изменения парсинга времени) —
просто перегнать backfill за нужный период, поля обновятся:

```bash
py scripts/backfill_history.py --from 2024-07-20 --to 2025-05-31
```

---

## Что НЕ делать

- Не запускать `manual_run.py daily` без `--test` для отладки — пост улетит в реальный канал.
- Не запускать `init_test_db.py` без `SCORE_ENV=test` — скрипт всё равно откажется, но не доводи.
- Не запускать backfill за гигантский период с `--sleep 0` — API уйдёт в rate-limit, дни начнут падать.
- Не делать `DROP TABLE` руками в проде — миграции через `DataManager/sql_scripts.txt`,
  раздел «PENDING ON PROD».
