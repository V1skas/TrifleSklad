# Инструкция по запуску `scripts/repair_issued_products.py`

Скрипт восстанавливает (`is_deleted = False`) и переносит ранее выданные ТМЦ (`ISSUE` и `CLIENT_ISSUE`) на баланс целевого объекта и владельца из последнего актуального документа выдачи.

По умолчанию скрипт **всегда запускается в режиме `dry-run`** (все изменения откатываются в конце транзакции). Реальная запись в БД выполняется только при явном флаге `--apply`.

---

## Параметры CLI

- `--db-url <URL>` — строка подключения SQLAlchemy. Если не указана, берётся `DB_URL` из окружения (`rxconfig.DB_URL`, по умолчанию `sqlite:///reflex.db`). В Docker-контейнере `web` переменная `DB_URL` уже задана и указывает на MySQL (`db:3306`).
- `--apply` — применить изменения в БД (без флага выполняется безопасный `dry-run`).
- `--only-non-uniq` — обновлять только несерийные позиции (`ProductCatalog.uniq == False`), пропуская рассинхронизированные серийные.
- `--report-json <path>` — сохранить полный JSON-отчёт (`changes`, `anomalies`, сводные счётчики).

---

## Сценарий 1: Запуск в Docker на проде (MySQL 8)

Все команды выполняются на сервере из корня репозитория (где лежит `docker-compose.yml` и `.env`).

### Шаг 1. Убедиться, что скрипт попал в контейнер `web`

`Dockerfile` копирует каталог `scripts/` в `/TrifleSklad/scripts/`. После обновления кода на сервере пересоберите и перезапустите `web` (если ещё не делали этого):

```sh
docker compose up -d --build web
```

Проверить наличие скрипта и его справку внутри контейнера:

```sh
docker compose exec web uv run python scripts/repair_issued_products.py --help
```

### Шаг 2. Сделать бэкап MySQL перед любыми изменениями

```sh
docker compose exec -T db sh -c \
  'mysqldump -u"$MYSQL_USER" -p"$MYSQL_PASSWORD" --single-transaction --routines --triggers "$MYSQL_DATABASE"' \
  > "backup_before_repair_$(date +%Y%m%d_%H%M%S).sql"
```

> Если у пользователя `$MYSQL_USER` не хватает прав на `--routines`/`--triggers`, используйте `root`:
> ```sh
> docker compose exec -T db sh -c \
>   'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --routines --triggers "$MYSQL_DATABASE"' \
>   > "backup_before_repair_$(date +%Y%m%d_%H%M%S).sql"
> ```

Проверьте, что дамп не пустой:

```sh
ls -lh backup_before_repair_*.sql
```

### Шаг 3. Запустить `dry-run` и выгрузить JSON-отчёт

Отчёт удобно сохранять в `/TrifleSklad/data/` (персистентный том `app_data`) и затем копировать на хост:

```sh
docker compose exec web uv run python scripts/repair_issued_products.py \
  --report-json /TrifleSklad/data/repair_dry_run.json

docker compose cp web:/TrifleSklad/data/repair_dry_run.json ./repair_dry_run.json
```

Проверьте вывод в консоли и файл `repair_dry_run.json`:
- `anomalies` — единицы, пропущенные защитами (удалённый целевой `Storage`/`Owner` или backdated `WRITE_OFF`/`SALE` с `id > issue.id`);
- `uniq_updated` — если > 0, в `changes` с `"uniq": true` будут рассинхронизированные серийные единицы (их стоит просмотреть глазами; если нужно исправить только несерийные, добавьте `--only-non-uniq`).

### Шаг 4. Применить изменения (`--apply`)

Полное применение (все рассинхронизированные выданные ТМЦ):

```sh
docker compose exec web uv run python scripts/repair_issued_products.py \
  --apply \
  --report-json /TrifleSklad/data/repair_applied.json

docker compose cp web:/TrifleSklad/data/repair_applied.json ./repair_applied.json
```

Либо **только несерийные** (`uniq == False`):

```sh
docker compose exec web uv run python scripts/repair_issued_products.py \
  --only-non-uniq \
  --apply \
  --report-json /TrifleSklad/data/repair_applied.json
```

### Шаг 5. Проверить идемпотентность

Повторный `dry-run` сразу после `--apply` должен показать `updated_total: 0` (а при `--only-non-uniq` — `0` для несерийных):

```sh
docker compose exec web uv run python scripts/repair_issued_products.py
```

Перезапуск контейнера `web` после скрипта **не требуется** — приложение читает актуальное состояние напрямую из БД.

### Откат из бэкапа (если потребуется)

```sh
docker compose exec -T db sh -c \
  'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"' \
  < backup_before_repair_YYYYMMDD_HHMMSS.sql
```

---

## Сценарий 2: Локальный запуск (SQLite `reflex.db`)

### Шаг 1. Сделать копию `reflex.db`

```sh
cp reflex.db "reflex.db.backup_$(date +%Y%m%d_%H%M%S)"
```

### Шаг 2. Проверить в режиме `dry-run`

```sh
uv run python scripts/repair_issued_products.py --report-json repair_dry_run.json
```

### Шаг 3. Применить изменения

```sh
uv run python scripts/repair_issued_products.py --apply --report-json repair_applied.json
```

### Запуск на произвольной БД (через `--db-url`)

```sh
# Другой локальный SQLite-файл
uv run python scripts/repair_issued_products.py \
  --db-url sqlite:///path/to/copy_reflex.db \
  --report-json repair_dry_run.json

# Удалённая или проброшенная MySQL
uv run python scripts/repair_issued_products.py \
  --db-url "mysql+pymysql://USER:PASSWORD@127.0.0.1:3306/DB_NAME" \
  --report-json repair_dry_run.json
```

---

## Расшифровка счётчиков отчёта

| Поле | Значение |
|---|---|
| `total_candidates` | Всего единиц `Product`, участвовавших хотя бы в одной неотменённой выдаче (`ISSUE` / `CLIENT_ISSUE`) |
| `already_ok` | Уже в целевом состоянии (`is_deleted == False`, целевой `Storage` и `Owner`) — не трогаются |
| `skipped_not_issued` | Последнее актуальное движение единицы — не выдача (уже возвращена, перемещена, списана или продана) |
| `skipped_uniq` | Пропущено серийных (`uniq == True`) при включённом `--only-non-uniq` |
| `updated_total` | Количество обновлённых (или планируемых к обновлению в `dry-run`) единиц |
| `restored_from_deleted` | Сколько из них переведено из `is_deleted = True` в `False` |
| `storage_updated` / `owner_updated` | Сколько единиц сменили `id_storage` / `id_owner` |
| `non_uniq_updated` / `uniq_updated` | Разбивка обновлённых по `ProductCatalog.uniq` |
| `anomalies` | Список пропущенных проблемных единиц с причиной (`missing_or_deleted_storage`, `missing_or_deleted_owner`, `backdated_write_off_or_sale_after_issue`) |
