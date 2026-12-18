# Ручные команды

Установите зависимости и пакет проекта в выбранном окружении Python.

```powershell
py -m pip install -r requirements.txt
py -m pip install -e .
```

## Выбор профиля

Ручные команды требуют `--env dev`, `--env test` или `--env prod`. Вместо прежнего `--test` указывайте `--env test`. Службы получают обязательный `SCORE_ENV` из конфигурации запуска. Если в оболочке уже задан `SCORE_ENV`, он должен совпадать с явным флагом.

| Профиль | Источник настроек | Данные и доставка |
| --- | --- | --- |
| DEV | Переменные процесса `SCORE_DEV_*` | Локальная `DbScore_test`, роль чтения, консоль |
| Локальный TEST | `.env.test` в корне проекта | Локальная `DbScore` или отдельная копия прогона, консоль |
| Серверный TEST | Файл из `SCORE_CONFIG_FILE` | Выделенная БД пилота, консоль |
| PROD | Файл из `SCORE_CONFIG_FILE`, сервер с `SCORE_DEPLOYMENT=server` | Рабочая БД и адресаты, разрешённые политикой |

Для каждого профиля оператор задаёт `SCORE_POLICY_FILE`. Это отдельный JSON с допустимыми ресурсами под управлением владельца стенда. Для PROD монтируйте политику только для чтения и держите секреты в отдельном файле вне Git и образа. Серверный TEST также требует `SCORE_DEPLOYMENT=server`. Не дублируйте параметры ресурсов из файлов в переменных процесса.

Политика содержит `mode`, общие `resources` и при необходимости `targets`. Для обучения используется `train`, для повторяемого прогона `run:<ID>`, для подготовки его схемы `prepare:<ID>`. Цель дополняет общие ресурсы. Укажите точные `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER` и идентификатор `DB_CLUSTER` для каждой разрешённой цели. Пароль `DB_PASSWORD` задаётся в профиле. Администратор стенда устанавливает защищённый признак кластера, проверяет владельца копии и выдаёт отдельные права для подготовки, приложения и обучения.

Для нового стенда используйте [SQL выдачи прав](requirements/environment-roles.sql). Подготовьте отдельные непривилегированные логины без членства в других ролях. Используйте разные логины и секреты для TEST и PROD. Выполняйте скрипт от имени владельца стенда после сверки фактического сервера и назначения БД. Для PROD применяйте изменение прав по процедуре выпуска.

```sh
psql -X --dbname DbScore -v database=DbScore -v mode=test -v cluster_id=test-lab \
  -v app_role=score_test_app -v train_role=score_test_train \
  -v dataset_state=pending -v dataset_version=initial -f docs/requirements/environment-roles.sql
```

Для временного стенда передайте `mode=test-run`, `run_id` и `prepare_role`. Таблицы, которые разрешено пересоздавать на временной копии, должны принадлежать её роли подготовки. Для миграций, выполняемых отдельным владельцем, примените правила `ALTER DEFAULT PRIVILEGES` к этому владельцу. Для пустой схемы без проверенной истории указывайте состояние `pending`. Перевод в `clean` выполняет администратор после сверки происхождения и полноты набора. При восстановлении копии сформируйте новый признак стенда из проверенных данных развёртывания.

## Локальный прогноз dev

Задайте `SCORE_DEV_DB_HOST`, `SCORE_DEV_DB_PORT`, `SCORE_DEV_DB_NAME`, `SCORE_DEV_DB_USER` и `SCORE_DEV_GLICKO_RF_MODEL_PATH` в переменных текущего процесса. Для DEV допустимы только локальный адрес и имя `DbScore_test`. Используйте выделенную роль чтения.

```powershell
$scoreDevPassword = Read-Host 'Пароль роли DEV' -AsSecureString
$env:SCORE_DEV_DB_PASSWORD = [System.Net.NetworkCredential]::new('', $scoreDevPassword).Password
$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
py scripts/dev_predict.py --env dev
Remove-Item Env:SCORE_DEV_DB_PASSWORD
```

Скрипт выбирает последнюю календарную дату матчей по Москве и выводит прогнозы в консоль. Для расчёта нужны проверенная БД и модель.

## Тестовый прогон

Настройте локальный профиль на основную `DbScore` и подготовьте контрольный день матчей. Для `predict` и `full` укажите разрешённый `GLICKO_RF_MODEL_PATH`. Для `sync`, `full` и догрузки укажите одинаковый `SSTATS_BASE_URL` в профиле и политике. Для API с авторизацией задайте `SSTATS_AUTH` со значением `query` в политике, а `SSTATS_API_KEY` — в профиле. Для имитации без авторизации используйте `SSTATS_AUTH` со значением `none`.

```powershell
py scripts/manual_run.py predict --date 2026-05-17 --env test
py scripts/manual_run.py full --date 2026-05-17 --env test
py scripts/manual_run.py daily --date 2026-05-18 --env test
```

Черновой цикл показывает результат до отката. Связанные шаги выполняйте одной командой `full`. Для нескольких процессов, остановки, миграций или проверки расписания настройте изолированную копию с ID прогона. Команды этого прогона используют одну копию.

```powershell
py scripts/manual_run.py predict --date 2026-05-17 --env test --run-id acceptance01
py scripts/manual_run.py bets --date 2026-05-17 --env test --run-id acceptance01
py scripts/manual_run.py settle --date 2026-05-17 --env test --run-id acceptance01
```

Для тестового планировщика задайте службе `SCORE_ENV=test` и `SCORE_RUN_ID`. Текущая доставка DEV и TEST выводит сообщения в консоль. Проверка закрытых каналов предусмотрена в [04_02](project/tasks/04-refactor-workflow.md#подзадачи) и [05_01](project/tasks/05-production-pilot.md#подзадачи).

## Подготовка временной базы TEST

Администратор стенда создаёт выделенную базу и закрепляет её ID в политике и защищённом признаке БД. Для репетиции миграций подготовьте пустую БД и отдельную копию контрольных данных. Настройте профиль на выделенную роль подготовки.

```powershell
py scripts/init_test_db.py --env test --run-id acceptance01
```

Обычная инициализация сохраняет данные. Пересоздание bankroll-таблиц требует флага `--recreate-bankroll-tables`, цели `prepare:<ID>` и подтверждённой принадлежности БД к этому прогону. Перед выводом копии из эксплуатации проверьте её владельца и идентификатор. Применяйте правила удаления из [AGENTS.md](../AGENTS.md#удаление-и-восстановление).

## Догрузка и обучение

Догрузка V1 работает только с РПЛ (`LeagueId=235`). Коэффициенты и рейтинги Glicko поступают из sstats. Проверьте даты, внешние ID, повторы, результаты и полноту признаков. Отдельно подтвердите сохранение истории в основной TEST.

```powershell
py scripts/backfill_history.py --from 2026-05-15 --to 2026-05-18 --env test --accept-history
```

Для обучения переключите настройки на роль чтения чистой основной TEST и укажите дату отсечения. Дата исключается из обучающей выборки. Каталог `TRAIN_OUTPUT_DIR` указывается в политике. Передайте путь к новому файлу в этом каталоге.

```powershell
py -m score_predictor.ml.experiments.glicko_rf_v2 --env test --cutoff 2026-03-03 --output artifacts/test/glicko_rf_v2_20260303.pkl
```

Сверьте версию набора, число строк, дату отсечения и идентификатор артефакта в журнале. Согласуйте поставку версии модели отдельно.

## Службы и подготовка запуска на проде

Для API задайте профиль и разрешённые пути модели и CSV. Для `score-bot` подготовьте разрешённые БД, модель, источник матчей, идентичности бота и VK, каналы и назначение стартового сообщения согласно конфигурации. Храните рабочие токены в серверном файле настроек. Сначала подтвердите [сценарии V1](requirements/rpl-bot.md) на пилоте.

Перед запуском Compose укажите пути хоста в `SCORE_SERVICE_ENV_FILE`, `SCORE_SERVER_CONFIG`, `SCORE_SERVER_POLICY` и `SCORE_SERVER_MODELS`. В служебном файле задайте `SCORE_ENV`, `SCORE_DEPLOYMENT=server`, `SCORE_CONFIG_FILE=/run/score/config.env` и `SCORE_POLICY_FILE=/run/score/policy.json`. Указывайте смонтированные пути внутри контейнера в политике и файле настроек.

```sh
docker compose config --quiet
docker compose build score_predictor
```

После приёмки пилота запуск и остановку планировщика выполняют на целевом сервере.

```sh
docker compose up -d score_predictor
docker compose ps score_predictor
docker compose stop score_predictor
```

Для ручных расчётов на сервере передайте явный PROD и дату. При включённой публикации используйте профиль с заранее проверенными адресатами.

```sh
python scripts/manual_run.py settle --date 2026-05-17 --env prod
```

Проверки границ и ожидаемые отказы перечислены в [ТЗ](requirements/environment-isolation.md#приёмка).
