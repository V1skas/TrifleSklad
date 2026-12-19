#!/usr/bin/env python3
"""CLI-утиліта перенесення даних зі старого складу (pg_dump .sql/.sql.gz + дельта-скрипти) у TrifleSklad (TS-55).

Приклади запуску:
  # Сухий прогін базового дампу:
  uv run python scripts/migrate_legacy_db.py --sql-dump sklad_2026-12-03.sql --dry-run

  # Дамп + доповнення за період після зняття бекапу (один або кілька SQL-файлів):
  uv run python scripts/migrate_legacy_db.py \\
    --sql-dump sklad_2026-12-03.sql \\
    --sql-delta delta_2026-12-04.sql delta_2026-12-05.sql \\
    --usd-rate 2026-12-08=41.85 \\
    --no-network-rates

  # Повторний дельта-прогін по вже мігрованій БД (новий повний дамп або базовий + дельта):
  uv run python scripts/migrate_legacy_db.py --sql-dump sklad_2026-12-10.sql.gz

  # Читання розпакованого потоку з stdin:
  gunzip -c sklad_2026-12-10.sql.gz | uv run python scripts/migrate_legacy_db.py --sql-dump -
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict

from sqlmodel import create_engine

# Забезпечуємо імпорт `TrifleSklad` при прямому виклику `python scripts/migrate_legacy_db.py`
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.legacy_migrator.migrator import MigrationReport, run_migration  # noqa: E402
from scripts.legacy_migrator.rates import NbuRatesProvider, normalize_iso_date  # noqa: E402
from scripts.legacy_migrator.source import PgSourceReader, SqlDumpSourceReader  # noqa: E402


def _default_target_db_url() -> str:
    from rxconfig import DB_URL

    return DB_URL


def _parse_usd_rates(raw_items: list[str], parser: argparse.ArgumentParser) -> Dict[str, float]:
    parsed: Dict[str, float] = {}
    for raw in raw_items:
        if "=" not in raw:
            parser.error(f"Невірний формат --usd-rate '{raw}': очікується YYYY-MM-DD=RATE")
        date_part, rate_part = raw.split("=", 1)
        norm_date = normalize_iso_date(date_part.strip(), default="")
        if not norm_date:
            parser.error(f"Невірна дата в --usd-rate '{raw}': очікується YYYY-MM-DD=RATE")
        try:
            rate = float(rate_part.strip().replace(",", "."))
        except ValueError:
            parser.error(f"Невірне числове значення курсу в --usd-rate '{raw}'")
        if rate <= 0:
            parser.error(f"Курс у --usd-rate повинен бути > 0 ('{raw}')")
        parsed[norm_date] = rate
    return parsed


def _print_summary(report: MigrationReport) -> None:
    mode = "DRY-RUN (ЗМІНИ ВІДКОЧЕНО)" if report.dry_run else "COMMITTED (ЗБЕРЕЖЕНО)"
    print(f"=== Звіт міграції старого складу [{mode}] ===")
    print(
        f"Цільовий склад ID: {report.warehouse_target_id} | "
        f"Власник ID: {report.owner_id} | Оплата ID: {report.payment_type_id}"
    )
    print(
        f"Довідники (створено / перевикористано): "
        f"категорії {report.categories_created}/{report.categories_reused}, "
        f"каталог {report.catalog_created}/{report.catalog_reused}, "
        f"постачальники {report.suppliers_created}/{report.suppliers_reused}, "
        f"працівники {report.workers_created}/{report.workers_reused}, "
        f"місця {report.storages_created}/{report.storages_reused}"
    )
    print(
        f"Контур А (Склад):       {report.contour_a_migrated} / {report.contour_a_candidates} "
        f"(серійних={report.contour_a_serial_migrated}, несерійних партій={report.contour_a_bulk_migrated})"
    )
    print(
        f"Контур Б (Техплощадки): {report.contour_b_migrated} / {report.contour_b_candidates} "
        f"(серійних={report.contour_b_serial_migrated}/{report.contour_b_serial_candidates}, "
        f"несерійних={report.contour_b_bulk_migrated}/{report.contour_b_bulk_candidates})"
    )
    print(
        f"Контур В (Клієнти):     {report.contour_c_migrated} / {report.contour_c_candidates} "
        f"(серійних={report.contour_c_serial_migrated}/{report.contour_c_serial_candidates} "
        f"із {report.contour_c_total_serial_rows} історичних, "
        f"несерійних={report.contour_c_bulk_migrated}/{report.contour_c_bulk_candidates})"
    )
    print(
        f"Документи та одиниці: створено Product={report.products_created}, "
        f"постачань={report.admissions_created}, видач={report.issues_created}, "
        f"видач клієнтам={report.client_issues_created}, записів аудиту={report.audit_logs_created}"
    )
    print(
        f"Дельта-переходи: переміщено/повернуто={report.delta_relocated}, "
        f"коригування партій={report.delta_bulk_adjusted}, "
        f"списано={report.delta_written_off}, "
        f"пропущено (змінено в новій БД)={report.skipped_prod_modified_units}"
    )
    print(
        f"Особливості: USD->UAH позицій={report.usd_tovars_converted}, "
        f"санітайзер={len(report.sanitized_tovars)}, "
        f"пропущено (вже перенесені)={report.skipped_already_mapped}, "
        f"пропущено (колізії s/n у цільовій БД)={len(report.skipped_existing_serials)}"
    )
    if report.usd_rate_fallbacks:
        preview = ", ".join(
            f"{w['requested_date']}->{w['fallback_date']} ({w['rate']})"
            for w in report.usd_rate_fallbacks[:5]
        )
        print(
            f"УВАГА (USD курси з fallback > 4 днів, всього {len(report.usd_rate_fallbacks)}): {preview}"
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Перенесення даних зі старого складу (SQL-дамп pg_dump + дельта-скрипти) у TrifleSklad."
    )
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument(
        "--sql-dump",
        help="Шлях до pg_dump файлу (.sql, .sql.gz) або '-' для читання зі stdin.",
    )
    src.add_argument(
        "--pg-dsn",
        help="Опційний DSN підключення до PostgreSQL (читається у READ ONLY; потребує psycopg2).",
    )
    parser.add_argument(
        "--sql-delta",
        nargs="+",
        default=[],
        help="Додаткові SQL/DML-скрипти (.sql / .sql.gz), що застосовуються послідовно після --sql-dump.",
    )
    parser.add_argument(
        "--target-db-url",
        default=None,
        help="SQLAlchemy URL цільової БД (типово береться DB_URL з rxconfig.py / env).",
    )
    parser.add_argument("--owner-title", default="Старий склад", help="Назва власника для перенесених ТМЦ.")
    parser.add_argument(
        "--payment-type-title",
        default="Міграція (старий склад)",
        help="Назва службового типу оплати для постачань.",
    )
    parser.add_argument("--actor-login", default="admin", help="Логін автора рухів та записів audit_log.")
    parser.add_argument(
        "--target-warehouse-id",
        type=int,
        default=None,
        help="Явний ID цільового складу в новій БД (якщо склад названий інакше).",
    )
    parser.add_argument("--dry-run", action="store_true", help="Виконати без збереження змін (відкат транзакції).")
    parser.add_argument(
        "--no-network-rates",
        action="store_true",
        help="Не робити онлайн-запитів до API НБУ (використовувати лише локальний кеш і --usd-rate).",
    )
    parser.add_argument(
        "--usd-rate",
        action="append",
        default=[],
        metavar="YYYY-MM-DD=RATE",
        help="Явний курс USD->UAH на дату (можна вказувати кілька разів; пріоритет вищий за кеш/API НБУ).",
    )
    parser.add_argument("--report-out", type=Path, default=None, help="Зберегти JSON-звіт звірки у файл.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.pg_dsn and args.sql_delta:
        parser.error("--sql-delta підтримується лише разом із --sql-dump.")

    manual_rates = _parse_usd_rates(args.usd_rate, parser)
    db_url = args.target_db_url or _default_target_db_url()

    if args.pg_dsn:
        reader = PgSourceReader(args.pg_dsn)
    else:
        reader = SqlDumpSourceReader([args.sql_dump, *args.sql_delta])
    snapshot = reader.read()

    engine = create_engine(db_url)
    rates = NbuRatesProvider(
        allow_network=not args.no_network_rates,
        manual_rates=manual_rates,
    )
    report = run_migration(
        engine,
        snapshot,
        rates=rates,
        owner_title=args.owner_title,
        payment_type_title=args.payment_type_title,
        actor_login=args.actor_login,
        target_warehouse_id=args.target_warehouse_id,
        dry_run=args.dry_run,
    )
    _print_summary(report)
    if args.report_out is not None:
        args.report_out.parent.mkdir(parents=True, exist_ok=True)
        args.report_out.write_text(
            json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"Звіт збережено у {args.report_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
