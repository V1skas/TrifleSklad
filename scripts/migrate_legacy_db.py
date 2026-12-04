#!/usr/bin/env python3
"""CLI-утиліта перенесення даних зі старого PostgreSQL-складу у TrifleSklad (TS-55).

Приклади запуску:
  # Сухий прогін з дампу pg_dump у тимчасову або прод-БД:
  uv run python scripts/migrate_legacy_db.py --sql-dump sklad_2026-12-03.sql --dry-run

  # Бойове перенесення напряму з PostgreSQL (READ ONLY) у MySQL 8:
  uv run python scripts/migrate_legacy_db.py \\
    --pg-dsn postgresql://sklad_ro:secret@10.0.0.5:5432/sklad \\
    --target-db-url mysql+pymysql://user:pass@127.0.0.1:3306/triflesklad
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from sqlmodel import create_engine

# Забезпечуємо імпорт `TrifleSklad` при прямому виклику `python scripts/migrate_legacy_db.py`
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.legacy_migrator.migrator import MigrationReport, run_migration  # noqa: E402
from scripts.legacy_migrator.rates import NbuRatesProvider  # noqa: E402
from scripts.legacy_migrator.source import PgSourceReader, SqlDumpSourceReader  # noqa: E402


def _default_target_db_url() -> str:
    from rxconfig import DB_URL

    return DB_URL


def _print_summary(report: MigrationReport) -> None:
    mode = "DRY-RUN (ЗМІНИ ВІДКОЧЕНО)" if report.dry_run else "COMMITTED (ЗБЕРЕЖЕНО)"
    print(f"=== Звіт міграції старого складу [{mode}] ===")
    print(f"Цільовий склад ID: {report.warehouse_target_id} | Власник ID: {report.owner_id} | Оплата ID: {report.payment_type_id}")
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
        f"(серійних={report.contour_a_serial_migrated}, партій={report.contour_a_bulk_migrated})"
    )
    print(f"Контур Б (Техплощадки): {report.contour_b_migrated} / {report.contour_b_candidates} (лише серійні)")
    print(
        f"Контур В (Клієнти):     {report.contour_c_migrated} / {report.contour_c_candidates} активних "
        f"(з {report.contour_c_total_serial_rows} історичних серійних)"
    )
    print(
        f"Документи: постачань={report.admissions_created}, видач={report.issues_created}, "
        f"видач клієнтам={report.client_issues_created}, записів аудиту={report.audit_logs_created}"
    )
    print(
        f"Особливості: USD->UAH позицій={report.usd_tovars_converted}, "
        f"санітайзер={len(report.sanitized_tovars)}, "
        f"пропущено (вже перенесені)={report.skipped_already_mapped}, "
        f"пропущено (колізії s/n у цільовій БД)={len(report.skipped_existing_serials)}"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Перенесення залишків зі старого складу PostgreSQL у TrifleSklad."
    )
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--pg-dsn", help="DSN підключення до PostgreSQL (читається у READ ONLY).")
    src.add_argument("--sql-dump", type=Path, help="Шлях до pg_dump .sql файлу для автономного читання.")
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
        help="Не робити онлайн-запитів до API НБУ (використовувати лише локальний кеш).",
    )
    parser.add_argument("--report-out", type=Path, default=None, help="Зберегти JSON-звіт звірки у файл.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    db_url = args.target_db_url or _default_target_db_url()

    reader = PgSourceReader(args.pg_dsn) if args.pg_dsn else SqlDumpSourceReader(args.sql_dump)
    snapshot = reader.read()

    engine = create_engine(db_url)
    rates = NbuRatesProvider(allow_network=not args.no_network_rates)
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
