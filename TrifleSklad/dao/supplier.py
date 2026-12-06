import math
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import exists, or_
from sqlalchemy.orm import joinedload
from sqlmodel import Session, func, select

from TrifleSklad.declared import MovementsStatus
from TrifleSklad.models import (
    Admission,
    Movement,
    MovementProductsCatalog,
    NDSRate,
    PaymentType,
    Posting,
    ProductCatalog,
    Supplier,
)
from TrifleSklad.services._catalog_helpers import apply_sort_specs, like_ci, normalize_search


class SupplierDao:
    @staticmethod
    def get_all(session: Session, with_del: bool = False) -> Sequence[Supplier]:
        statement = select(Supplier)
        if not with_del:
            statement = statement.where(Supplier.is_deleted == False)
        return session.exec(statement).all()

    @staticmethod
    def get_by_id(id: int, session: Session, with_del: bool = False) -> Optional[Supplier]:
        statement = select(Supplier).where(Supplier.id == id)
        if not with_del:
            statement = statement.where(Supplier.is_deleted == False)
        return session.exec(statement).one_or_none()

    @staticmethod
    def exists_by_title(title: str, session: Session, exclude_id: Optional[int] = None) -> bool:
        statement = select(Supplier).where(Supplier.title == title).where(Supplier.is_deleted == False)
        if exclude_id is not None:
            statement = statement.where(Supplier.id != exclude_id)
        return session.exec(statement).one_or_none() is not None

    @staticmethod
    def _build_filters(
        search_str: Optional[str] = None,
        chip_filter: str = "all",
    ) -> List:
        clauses: List = [Supplier.is_deleted == False]
        term = normalize_search(search_str)
        if term:
            clauses.append(
                or_(
                    like_ci(Supplier.title, term),
                    like_ci(Supplier.edrpou, term),
                    like_ci(Supplier.contact_person, term),
                    like_ci(Supplier.contact_phone, term),
                    like_ci(Supplier.email, term),
                )
            )

        active_adm_exists = exists(
            select(Admission.id)
            .join(Movement, Movement.id == Admission.id)
            .where(Admission.id_supplier == Supplier.id)
            .where(Movement.status != MovementsStatus.CANCELED)
        )
        if chip_filter == "active":
            clauses.append(active_adm_exists)
        elif chip_filter == "no_admissions":
            clauses.append(~active_adm_exists)
        return clauses

    @staticmethod
    def get_page(
        session: Session,
        *,
        search_str: Optional[str] = None,
        chip_filter: str = "all",
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        page: int = 1,
        limit: int = 20,
    ) -> Tuple[int, int, Sequence[Supplier]]:
        clauses = SupplierDao._build_filters(search_str=search_str, chip_filter=chip_filter)
        total_count = int(
            session.exec(select(func.count(Supplier.id)).where(*clauses)).one() or 0
        )
        total_pages = max(math.ceil(total_count / limit), 1)
        safe_page = min(max(page, 1), total_pages)
        skip = (safe_page - 1) * limit

        statement = select(Supplier).where(*clauses)
        col_map = {
            "id": Supplier.id,
            "title": func.lower(Supplier.title),
            "edrpou": func.lower(func.coalesce(Supplier.edrpou, "")),
            "contact_person": func.lower(func.coalesce(Supplier.contact_person, "")),
        }
        requested_cols = {c for c, _ in (sort_specs or [])}
        if "admissions_count" in requested_cols:
            col_map["admissions_count"] = (
                select(func.count(Admission.id))
                .join(Movement, Movement.id == Admission.id)
                .where(Admission.id_supplier == Supplier.id)
                .where(Movement.status != MovementsStatus.CANCELED)
                .scalar_subquery()
            )
        if "total_sum" in requested_cols:
            col_map["total_sum"] = (
                select(func.coalesce(func.sum(Movement.total_cost), 0.0))
                .join(Admission, Admission.id == Movement.id)
                .where(Admission.id_supplier == Supplier.id)
                .where(Movement.status != MovementsStatus.CANCELED)
                .scalar_subquery()
            )
        if "last_date" in requested_cols:
            col_map["last_date"] = (
                select(func.coalesce(func.max(Movement.date), ""))
                .join(Admission, Admission.id == Movement.id)
                .where(Admission.id_supplier == Supplier.id)
                .where(Movement.status != MovementsStatus.CANCELED)
                .scalar_subquery()
            )

        statement = apply_sort_specs(
            statement,
            sort_specs,
            col_map,
            (func.lower(Supplier.title).asc(), Supplier.id.asc()),
        )
        items = session.exec(statement.offset(skip).limit(limit)).all()
        return total_count, total_pages, items

    @staticmethod
    def get_stats_for_supplier_ids(
        session: Session, supplier_ids: Sequence[int]
    ) -> Dict[int, Tuple[int, float, str]]:
        """supplier_id -> (admissions_count, total_sum, last_date)."""
        if not supplier_ids:
            return {}
        rows = session.exec(
            select(
                Admission.id_supplier,
                func.count(Admission.id),
                func.coalesce(func.sum(Movement.total_cost), 0.0),
                func.max(Movement.date),
            )
            .join(Movement, Movement.id == Admission.id)
            .where(Admission.id_supplier.in_(list(supplier_ids)))
            .where(Movement.status != MovementsStatus.CANCELED)
            .group_by(Admission.id_supplier)
        ).all()
        return {
            int(sup_id): (
                int(cnt or 0),
                float(total_sum or 0.0),
                str(last_dt or ""),
            )
            for sup_id, cnt, total_sum, last_dt in rows
        }

    @staticmethod
    def get_supplier_admissions_page(
        session: Session,
        supplier_id: int,
        *,
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[Admission], bool]:
        items_cnt_subq = (
            select(func.count(MovementProductsCatalog.id))
            .where(MovementProductsCatalog.id_movement == Admission.id)
            .scalar_subquery()
        )
        statement = (
            select(Admission)
            .join(Movement, Movement.id == Admission.id)
            .outerjoin(PaymentType, PaymentType.id == Admission.id_payment_type)
            .outerjoin(NDSRate, NDSRate.id == Admission.id_nds_rate)
            .options(
                joinedload(Admission.movement),
                joinedload(Admission.payment_type),
                joinedload(Admission.nds_rate),
            )
            .where(Admission.id_supplier == supplier_id)
        )
        col_map = {
            "id": Admission.id,
            "date": Movement.date,
            "invoice_number": func.lower(func.coalesce(Admission.invoice_number, "")),
            "payment_type": func.lower(func.coalesce(PaymentType.title, "")),
            "nds": func.coalesce(NDSRate.rate, -1.0),
            "total_cost": func.coalesce(Movement.total_cost, 0.0),
            "items_count": items_cnt_subq,
            "status": Movement.status,
        }
        statement = apply_sort_specs(
            statement,
            sort_specs,
            col_map,
            (Movement.date.desc(), Admission.id.desc()),
        )
        rows = list(session.exec(statement.offset(offset).limit(limit + 1)).unique().all())
        has_more = len(rows) > limit
        return rows[:limit], has_more

    @staticmethod
    def get_supplier_admissions(
        session: Session, supplier_id: int, limit: int = 30
    ) -> List[Admission]:
        rows, _ = SupplierDao.get_supplier_admissions_page(
            session, supplier_id, limit=limit, offset=0
        )
        return rows

    @staticmethod
    def get_admission_items_summary(
        session: Session, movement_ids: Sequence[int]
    ) -> Dict[int, str]:
        if not movement_ids:
            return {}
        rows = session.exec(
            select(
                MovementProductsCatalog.id_movement,
                ProductCatalog.title,
                ProductCatalog.unit,
                MovementProductsCatalog.count,
            )
            .join(ProductCatalog, ProductCatalog.id == MovementProductsCatalog.id_product_catalog)
            .where(MovementProductsCatalog.id_movement.in_(list(movement_ids)))
            .order_by(MovementProductsCatalog.id.asc())
        ).all()
        grouped: Dict[int, List[str]] = {}
        for mid, title, unit, cnt in rows:
            unit_part = f" {unit}" if unit else ""
            grouped.setdefault(int(mid), []).append(f"{title} ({cnt}{unit_part})")
        result: Dict[int, str] = {}
        for mid, parts in grouped.items():
            if len(parts) <= 3:
                result[mid] = ", ".join(parts)
            else:
                result[mid] = f"{', '.join(parts[:3])} +{len(parts) - 3}"
        return result

    @staticmethod
    def count_active_admissions(session: Session, supplier_id: int) -> int:
        return int(
            session.exec(
                select(func.count(Admission.id))
                .join(Movement, Movement.id == Admission.id)
                .where(Admission.id_supplier == supplier_id)
                .where(Movement.status != MovementsStatus.CANCELED)
            ).one()
            or 0
        )

    @staticmethod
    def count_active_postings(session: Session, supplier_id: int) -> int:
        return int(
            session.exec(
                select(func.count(Posting.id))
                .join(Movement, Movement.id == Posting.id)
                .where(Posting.id_supplier == supplier_id)
                .where(Movement.status != MovementsStatus.CANCELED)
            ).one()
            or 0
        )

    @staticmethod
    def add_one(item: Supplier, session: Session) -> Supplier:
        session.add(item)
        return item

    @staticmethod
    def edit_one(item: Supplier, session: Session) -> Supplier:
        return session.merge(item)
