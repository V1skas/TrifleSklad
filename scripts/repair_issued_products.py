#!/usr/bin/env python3
"""CLI-утиліта відновлення та перенесення раніше виданих ТМЦ (ISSUE / CLIENT_ISSUE).

За старою бізнес-логікою несерійні (неунікальні) ТМЦ при видачі списувалися
(`is_deleted=True`) на складі-джерелі. Після скасування автосписання цей скрипт
безпечно та ідемпотентно відновлює (`is_deleted=False`) і переносить усі
актуально видані одиниці на цільовий об'єкт і цільового власника з останнього
актуального документа видачі.

Приклади запуску:
  # Сухий прогін (за замовчуванням, зміни відкочуються) зі збереженням JSON-звіту:
  uv run python scripts/repair_issued_products.py --report-json repair_dry_run.json

  # Застосувати зміни (після бекапу БД):
  uv run python scripts/repair_issued_products.py --apply --report-json repair_applied.json

  # Обробляти лише неунікальні (несерійні) ТМЦ на вказаній БД:
  uv run python scripts/repair_issued_products.py --db-url sqlite:///reflex.db --only-non-uniq --apply
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, TypeVar

from sqlalchemy.engine import Engine
from sqlmodel import Session, create_engine, select

# Забезпечуємо імпорт `TrifleSklad` при прямому виклику `python scripts/repair_issued_products.py`
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from TrifleSklad.declared import MovementsStatus, MovementsType  # noqa: E402
from TrifleSklad.models import (  # noqa: E402
    Movement,
    MovementProducts,
    MovementProductsCatalog,
    Owner,
    Product,
    ProductCatalog,
    Storage,
)

T = TypeVar("T")

_ISSUE_TYPES = (MovementsType.ISSUE, MovementsType.CLIENT_ISSUE)
_RECEIPT_TYPES = (MovementsType.ADMISSION, MovementsType.POSTING)
_WRITE_OFF_OR_SALE_TYPES = (MovementsType.WRITE_OFF, MovementsType.SALE)
_IN_CHUNK_SIZE = 500


@dataclass
class RepairReport:
    dry_run: bool = True
    only_non_uniq: bool = False
    total_candidates: int = 0
    already_ok: int = 0
    skipped_not_issued: int = 0
    skipped_uniq: int = 0
    updated_total: int = 0
    restored_from_deleted: int = 0
    storage_updated: int = 0
    owner_updated: int = 0
    by_movement_type: Dict[str, int] = field(
        default_factory=lambda: {"ISSUE": 0, "CLIENT_ISSUE": 0}
    )
    non_uniq_updated: int = 0
    uniq_updated: int = 0
    anomalies: List[Dict[str, Any]] = field(default_factory=list)
    changes: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _chunks(items: Sequence[T], size: int = _IN_CHUNK_SIZE) -> Iterable[Sequence[T]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _movement_type_code(movement_type: int) -> str:
    if movement_type == MovementsType.ISSUE:
        return "ISSUE"
    if movement_type == MovementsType.CLIENT_ISSUE:
        return "CLIENT_ISSUE"
    if movement_type == MovementsType.WRITE_OFF:
        return "WRITE_OFF"
    if movement_type == MovementsType.SALE:
        return "SALE"
    return str(movement_type)


def _default_db_url() -> str:
    from rxconfig import DB_URL

    return DB_URL


def repair_issued_products(
    engine: Engine,
    *,
    dry_run: bool = True,
    only_non_uniq: bool = False,
    batch_size: int = 500,
) -> RepairReport:
    """Відновлює та переносить раніше видані одиниці ТМЦ у єдиній транзакції.

    За замовчуванням (`dry_run=True`) виконує всі перевірки й зміни в транзакції,
    формує повний `RepairReport`, після чого відкочує транзакцію (`rollback`).
    """
    report = RepairReport(dry_run=dry_run, only_non_uniq=only_non_uniq)

    with engine.connect() as conn:
        trans = conn.begin()
        try:
            with Session(bind=conn) as session:
                # 1. Знайти всіх кандидатів — одиниці, що брали участь хоча б в одній
                #    нескасованій видачі (ISSUE / CLIENT_ISSUE).
                candidate_stmt = (
                    select(MovementProducts.id_product)
                    .join(
                        MovementProductsCatalog,
                        MovementProductsCatalog.id == MovementProducts.id_movement_product,
                    )
                    .join(Movement, Movement.id == MovementProductsCatalog.id_movement)
                    .where(Movement.status != MovementsStatus.CANCELED)
                    .where(Movement.type.in_(_ISSUE_TYPES))
                    .distinct()
                    .order_by(MovementProducts.id_product)
                )
                candidate_ids: List[int] = [
                    int(pid) for pid in session.exec(candidate_stmt).all() if pid is not None
                ]
                report.total_candidates = len(candidate_ids)

                if candidate_ids:
                    # Масове завантаження самих одиниць Product (без N+1).
                    products_by_id: Dict[int, Product] = {}
                    catalog_ids_set: set[int] = set()
                    for chunk in _chunks(candidate_ids):
                        for prod in session.exec(
                            select(Product).where(Product.id.in_(list(chunk)))
                        ).all():
                            if prod.id is not None:
                                products_by_id[prod.id] = prod
                                catalog_ids_set.add(prod.id_product_catalog)

                    # Масове завантаження повної історії нескасованих рухів усіх типів.
                    # Кортеж: (mov_id, mov_type, mov_date, dst_storage_id, dst_owner_id)
                    movements_by_unit: Dict[
                        int, Dict[int, Tuple[int, int, str, Optional[int], Optional[int]]]
                    ] = {}
                    dst_storage_ids_set: set[int] = set()
                    dst_owner_ids_set: set[int] = set()

                    for chunk in _chunks(candidate_ids):
                        mov_rows = session.exec(
                            select(
                                MovementProducts.id_product,
                                Movement.id,
                                Movement.type,
                                Movement.date,
                                Movement.id_destination_storage,
                                Movement.id_destination_owner,
                            )
                            .join(
                                MovementProductsCatalog,
                                MovementProductsCatalog.id
                                == MovementProducts.id_movement_product,
                            )
                            .join(
                                Movement,
                                Movement.id == MovementProductsCatalog.id_movement,
                            )
                            .where(Movement.status != MovementsStatus.CANCELED)
                            .where(MovementProducts.id_product.in_(list(chunk)))
                        ).all()

                        for prod_id, mov_id, mov_type, mov_date, dst_st, dst_own in mov_rows:
                            if prod_id is None or mov_id is None:
                                continue
                            unit_movs = movements_by_unit.setdefault(int(prod_id), {})
                            unit_movs[int(mov_id)] = (
                                int(mov_id),
                                int(mov_type),
                                str(mov_date or ""),
                                int(dst_st) if dst_st is not None else None,
                                int(dst_own) if dst_own is not None else None,
                            )
                            if dst_st is not None:
                                dst_storage_ids_set.add(int(dst_st))
                            if dst_own is not None:
                                dst_owner_ids_set.add(int(dst_own))

                    # Масове завантаження довідників: ProductCatalog, Storage, Owner.
                    catalogs_by_id: Dict[int, Tuple[str, bool]] = {}
                    for chunk in _chunks(sorted(catalog_ids_set)):
                        for cid, ctitle, cuniq in session.exec(
                            select(
                                ProductCatalog.id,
                                ProductCatalog.title,
                                ProductCatalog.uniq,
                            ).where(ProductCatalog.id.in_(list(chunk)))
                        ).all():
                            if cid is not None:
                                catalogs_by_id[int(cid)] = (str(ctitle or ""), bool(cuniq))

                    storages_deleted_by_id: Dict[int, bool] = {}
                    for chunk in _chunks(sorted(dst_storage_ids_set)):
                        for sid, sdel in session.exec(
                            select(Storage.id, Storage.is_deleted).where(
                                Storage.id.in_(list(chunk))
                            )
                        ).all():
                            if sid is not None:
                                storages_deleted_by_id[int(sid)] = bool(sdel)

                    owners_deleted_by_id: Dict[int, bool] = {}
                    for chunk in _chunks(sorted(dst_owner_ids_set)):
                        for oid, odel in session.exec(
                            select(Owner.id, Owner.is_deleted).where(
                                Owner.id.in_(list(chunk))
                            )
                        ).all():
                            if oid is not None:
                                owners_deleted_by_id[int(oid)] = bool(odel)

                    pending_in_batch = 0

                    # 2–4. Аналіз та оновлення кожної одиниці-кандидата.
                    for prod_id in candidate_ids:
                        prod = products_by_id.get(prod_id)
                        if prod is None:
                            continue

                        unit_movs_map = movements_by_unit.get(prod_id)
                        if not unit_movs_map:
                            report.skipped_not_issued += 1
                            continue

                        # Хронологічне впорядкування (ідентичне StockByDateReportService):
                        # прихід на ту саму дату передує витратним операціям.
                        ordered_movs = sorted(
                            unit_movs_map.values(),
                            key=lambda m: (
                                0 if m[1] in _RECEIPT_TYPES else 1,
                                m[2],
                                m[0],
                            ),
                        )
                        last_id, last_type, last_date, dst_st_id, dst_own_id = ordered_movs[-1]

                        # 3a. Останній рух не є видачею — товар уже повернуто/переміщено/списано/продано.
                        if last_type not in _ISSUE_TYPES:
                            report.skipped_not_issued += 1
                            continue

                        # 2b. Захист від backdated-конфліктів: WRITE_OFF або SALE із id > last_mov.id.
                        backdated_conflicts = [
                            m
                            for m in ordered_movs
                            if m[1] in _WRITE_OFF_OR_SALE_TYPES and m[0] > last_id
                        ]
                        if backdated_conflicts:
                            conflict = backdated_conflicts[-1]
                            report.anomalies.append(
                                {
                                    "product_id": prod_id,
                                    "movement_id": last_id,
                                    "reason": "backdated_write_off_or_sale_after_issue",
                                    "conflicting_movement_id": conflict[0],
                                    "conflicting_movement_type": _movement_type_code(conflict[1]),
                                    "conflicting_movement_date": conflict[2],
                                }
                            )
                            continue

                        # 3b. Одиниця вже у цільовому стані (сувора ідемпотентність).
                        if (
                            prod.is_deleted is False
                            and prod.id_storage == dst_st_id
                            and prod.id_owner == dst_own_id
                        ):
                            report.already_ok += 1
                            continue

                        cat_title, is_uniq = catalogs_by_id.get(
                            prod.id_product_catalog, ("", False)
                        )
                        if only_non_uniq and is_uniq:
                            report.skipped_uniq += 1
                            continue

                        # 3c. Перевірка валідності призначення (safety guards).
                        if (
                            dst_st_id is None
                            or dst_st_id not in storages_deleted_by_id
                            or storages_deleted_by_id[dst_st_id]
                        ):
                            report.anomalies.append(
                                {
                                    "product_id": prod_id,
                                    "movement_id": last_id,
                                    "reason": "missing_or_deleted_storage",
                                    "destination_storage_id": dst_st_id,
                                }
                            )
                            continue

                        if (
                            dst_own_id is None
                            or dst_own_id not in owners_deleted_by_id
                            or owners_deleted_by_id[dst_own_id]
                        ):
                            report.anomalies.append(
                                {
                                    "product_id": prod_id,
                                    "movement_id": last_id,
                                    "reason": "missing_or_deleted_owner",
                                    "destination_owner_id": dst_own_id,
                                }
                            )
                            continue

                        # 4. Оновлення одиниці та фіксація змін у звіті.
                        old_is_deleted = bool(prod.is_deleted)
                        old_storage_id = prod.id_storage
                        old_owner_id = prod.id_owner

                        prod.is_deleted = False
                        prod.id_storage = dst_st_id
                        prod.id_owner = dst_own_id
                        session.add(prod)

                        pending_in_batch += 1
                        if batch_size > 0 and pending_in_batch >= batch_size:
                            session.flush()
                            pending_in_batch = 0

                        type_code = _movement_type_code(last_type)
                        report.updated_total += 1
                        if old_is_deleted:
                            report.restored_from_deleted += 1
                        if old_storage_id != dst_st_id:
                            report.storage_updated += 1
                        if old_owner_id != dst_own_id:
                            report.owner_updated += 1
                        report.by_movement_type[type_code] = (
                            report.by_movement_type.get(type_code, 0) + 1
                        )
                        if is_uniq:
                            report.uniq_updated += 1
                        else:
                            report.non_uniq_updated += 1

                        report.changes.append(
                            {
                                "product_id": prod_id,
                                "catalog_title": cat_title,
                                "uniq": is_uniq,
                                "movement_id": last_id,
                                "movement_type": type_code,
                                "movement_date": last_date,
                                "old_is_deleted": old_is_deleted,
                                "old_storage_id": old_storage_id,
                                "old_owner_id": old_owner_id,
                                "new_storage_id": dst_st_id,
                                "new_owner_id": dst_own_id,
                            }
                        )

                    if pending_in_batch > 0:
                        session.flush()

            if dry_run:
                trans.rollback()
            else:
                trans.commit()
        except Exception:
            trans.rollback()
            raise

    return report


def _print_summary(report: RepairReport) -> None:
    mode = "DRY-RUN (ЗМІНИ ВІДКОЧЕНО)" if report.dry_run else "APPLIED (ЗМІНИ ЗБЕРЕЖЕНО)"
    print(f"=== Відновлення та перенесення виданих ТМЦ [{mode}] ===")
    if report.only_non_uniq:
        print("Режим фільтрації: лише несерійні (ProductCatalog.uniq == False)")
    print(f"Всього кандидатів (брали участь у ISSUE/CLIENT_ISSUE): {report.total_candidates}")
    print(f"  Уже у цільовому стані (already_ok):                  {report.already_ok}")
    print(f"  Пропущено (останній рух не видача):                  {report.skipped_not_issued}")
    if report.only_non_uniq or report.skipped_uniq:
        print(f"  Пропущено (унікальні при --only-non-uniq):           {report.skipped_uniq}")
    print(f"  Аномалії (пропущено через safety guards):            {len(report.anomalies)}")
    print(f"Оновлено одиниць (updated_total):                      {report.updated_total}")
    print(
        f"  З них: відновлено is_deleted=False={report.restored_from_deleted}, "
        f"змінено об'єкт={report.storage_updated}, змінено власника={report.owner_updated}"
    )
    print(
        f"  За типом видачі: ISSUE={report.by_movement_type.get('ISSUE', 0)}, "
        f"CLIENT_ISSUE={report.by_movement_type.get('CLIENT_ISSUE', 0)}"
    )
    print(
        f"  За типом ТМЦ: несерійні (uniq=False)={report.non_uniq_updated}, "
        f"серійні (uniq=True)={report.uniq_updated}"
    )

    if report.uniq_updated > 0:
        uniq_ids = [str(c["product_id"]) for c in report.changes if c["uniq"]]
        preview = ", ".join(uniq_ids[:15])
        suffix = f" ... (+{len(uniq_ids) - 15})" if len(uniq_ids) > 15 else ""
        print(
            f"УВАГА: серед оновлених є {report.uniq_updated} серійних (uniq=True) одиниць! "
            f"ID: {preview}{suffix}"
        )

    if report.anomalies:
        print(f"УВАГА: виявлено {len(report.anomalies)} аномалій (перші 10):")
        for item in report.anomalies[:10]:
            print(
                f"  - product_id={item['product_id']}, movement_id={item['movement_id']}, "
                f"reason={item['reason']}"
            )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Відновлення та перенесення раніше виданих ТМЦ (ISSUE / CLIENT_ISSUE) "
            "на баланс цільового об'єкта та власника."
        )
    )
    parser.add_argument(
        "--db-url",
        default=None,
        help="Рядок підключення SQLAlchemy (за замовчуванням rxconfig.DB_URL).",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Застосувати зміни у БД (без прапорця виконується безпечний dry-run із відкатом).",
    )
    parser.add_argument(
        "--only-non-uniq",
        action="store_true",
        help="Оновлювати лише позиції з ProductCatalog.uniq == False.",
    )
    parser.add_argument(
        "--report-json",
        default=None,
        help="Шлях для збереження повного JSON-звіту (зведення + changes + anomalies).",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    db_url = args.db_url or _default_db_url()
    engine = create_engine(db_url)

    report = repair_issued_products(
        engine,
        dry_run=not args.apply,
        only_non_uniq=args.only_non_uniq,
    )
    _print_summary(report)

    if args.report_json:
        report_path = Path(args.report_json)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"JSON-звіт збережено у: {report_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
