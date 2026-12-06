from typing import List, Optional, Sequence, Tuple

import reflex as rx

from TrifleSklad import routes
from TrifleSklad.audit import record_action
from TrifleSklad.audit.actions.supplier import SupplierCreated, SupplierDeleted, SupplierUpdated
from TrifleSklad.dao.supplier import SupplierDao
from TrifleSklad.declared import movements_status_list
from TrifleSklad.models import Supplier
from TrifleSklad.services._catalog_helpers import format_reasons_message, short_date
from TrifleSklad.services.catalog_dto import SupplierAdmissionRow, SupplierRow
from TrifleSklad.services.errors import ServiceError


class SupplierService:
    def get_list_items(self) -> Sequence[Supplier]:
        try:
            with rx.session() as session:
                items = SupplierDao.get_all(session)
                session.expunge_all()
                return items
        except Exception as e:
            print(f"[SupplierService][get_list_items][ERROR] {e}")
            raise

    def get_by_id(self, id: int) -> Optional[Supplier]:
        try:
            with rx.session() as session:
                item = SupplierDao.get_by_id(id, session)
                if item is not None:
                    session.expunge(item)
                return item
        except Exception as e:
            print(f"[SupplierService][get_by_id][ERROR] {e}")
            raise

    def get_page_with_stats(
        self,
        *,
        search_str: Optional[str] = None,
        chip_filter: str = "all",
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        page: int = 1,
        limit: int = 20,
    ) -> Tuple[int, int, List[SupplierRow]]:
        """Двофазна вибірка постачальників зі статистикою постачань."""
        try:
            with rx.session() as session:
                total_count, total_pages, items = SupplierDao.get_page(
                    session,
                    search_str=search_str,
                    chip_filter=chip_filter,
                    sort_specs=sort_specs,
                    page=page,
                    limit=limit,
                )
                stats_map = SupplierDao.get_stats_for_supplier_ids(
                    session, [s.id for s in items]
                )
                rows: List[SupplierRow] = []
                for s in items:
                    cnt, total_sum, last_dt = stats_map.get(s.id, (0, 0.0, ""))
                    rows.append(
                        SupplierRow(
                            id=s.id,
                            title=s.title,
                            edrpou=s.edrpou or "",
                            contact_person=s.contact_person or "",
                            contact_phone=s.contact_phone or "",
                            email=s.email or "",
                            address=s.address or "",
                            description=s.description or "",
                            admissions_count=cnt,
                            total_sum=total_sum,
                            total_sum_label=f"{total_sum:.2f}",
                            last_date=short_date(last_dt) if last_dt else "—",
                        )
                    )
                return total_count, total_pages, rows
        except Exception as e:
            print(f"[SupplierService][get_page_with_stats][ERROR] {e}")
            raise

    def get_supplier_summary_stats(self, supplier_id: int) -> Tuple[int, str, str]:
        try:
            with rx.session() as session:
                stats_map = SupplierDao.get_stats_for_supplier_ids(session, [supplier_id])
                cnt, total_sum, last_dt = stats_map.get(supplier_id, (0, 0.0, ""))
                return cnt, f"{total_sum:.2f}", (short_date(last_dt) if last_dt else "—")
        except Exception as e:
            print(f"[SupplierService][get_supplier_summary_stats][ERROR] {e}")
            raise

    def get_supplier_admissions_page(
        self,
        supplier_id: int,
        *,
        sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[SupplierAdmissionRow], bool]:
        try:
            with rx.session() as session:
                admissions, has_more = SupplierDao.get_supplier_admissions_page(
                    session,
                    supplier_id,
                    sort_specs=sort_specs,
                    limit=limit,
                    offset=offset,
                )
                summary_map = SupplierDao.get_admission_items_summary(
                    session, [adm.id for adm in admissions]
                )
                rows: List[SupplierAdmissionRow] = []
                for adm in admissions:
                    m = adm.movement
                    status = m.status if m is not None else 0
                    status_label = (
                        movements_status_list[status]
                        if 0 <= status < len(movements_status_list)
                        else "—"
                    )
                    nds_label = (
                        f"{adm.nds_rate.title} ({adm.nds_rate.rate}%)"
                        if adm.nds_rate is not None
                        else "Без ПДВ"
                    )
                    rows.append(
                        SupplierAdmissionRow(
                            id=adm.id,
                            date=short_date(m.date) if m is not None else "—",
                            invoice_number=(adm.invoice_number or "").strip() or "—",
                            payment_type=(
                                adm.payment_type.title if adm.payment_type is not None else "—"
                            ),
                            nds_label=nds_label,
                            status=status,
                            status_label=status_label,
                            total_cost_label=(
                                f"{m.total_cost:.2f}"
                                if m is not None and m.total_cost is not None
                                else "0.00"
                            ),
                            items_summary=summary_map.get(adm.id, "—"),
                            url=f"{routes.MOVEMENT_ADMISSIONS_VIEW_ID}{adm.id}",
                        )
                    )
                return rows, has_more
        except Exception as e:
            print(f"[SupplierService][get_supplier_admissions_page][ERROR] {e}")
            raise

    def get_supplier_admissions(
        self, supplier_id: int, limit: int = 30
    ) -> List[SupplierAdmissionRow]:
        rows, _ = self.get_supplier_admissions_page(supplier_id, limit=limit, offset=0)
        return rows

    @staticmethod
    def _delete_block_reason(supplier_id: int, session) -> str:
        reasons: List[str] = []
        adm_cnt = SupplierDao.count_active_admissions(session, supplier_id)
        if adm_cnt > 0:
            reasons.append(f"нескасованих постачань — {adm_cnt}")
        post_cnt = SupplierDao.count_active_postings(session, supplier_id)
        if post_cnt > 0:
            reasons.append(f"нескасованих оприбуткувань — {post_cnt}")
        return format_reasons_message("Неможливо видалити постачальника", reasons)

    def can_delete(self, supplier_id: int) -> Tuple[bool, str]:
        try:
            with rx.session() as session:
                item = SupplierDao.get_by_id(supplier_id, session)
                if item is None:
                    return False, "Постачальника не знайдено."
                reason = self._delete_block_reason(supplier_id, session)
                return (reason == "", reason)
        except Exception as e:
            print(f"[SupplierService][can_delete][ERROR] {e}")
            raise

    def add_one(self, item: Supplier, actor_login: str) -> Supplier:
        try:
            with rx.session() as session:
                if SupplierDao.exists_by_title(item.title, session):
                    raise ServiceError("Постачальник з такою назвою вже існує!")
                SupplierDao.add_one(item, session)
                session.flush()
                record_action(session, actor_login, item.id, SupplierCreated.for_create(item, session))
                session.commit()
                session.refresh(item)
                session.expunge(item)
                return item
        except ServiceError:
            raise
        except Exception as e:
            print(f"[SupplierService][add_one][ERROR] {e}")
            raise

    def edit_one(self, item: Supplier, actor_login: str) -> Supplier:
        try:
            with rx.session() as session:
                if SupplierDao.exists_by_title(item.title, session, exclude_id=item.id):
                    raise ServiceError("Постачальник з такою назвою вже існує!")
                old_snapshot = SupplierUpdated.snapshot(SupplierDao.get_by_id(item.id, session))
                merged = SupplierDao.edit_one(item, session)
                record_action(session, actor_login, item.id, SupplierUpdated.from_diff(old_snapshot, merged, session))
                session.commit()
                session.refresh(merged)
                session.expunge(merged)
                return merged
        except ServiceError:
            raise
        except Exception as e:
            print(f"[SupplierService][edit_one][ERROR] {e}")
            raise

    def delete_one(self, id: int, actor_login: str) -> bool:
        try:
            with rx.session() as session:
                item = SupplierDao.get_by_id(id, session)
                if item is None:
                    return False
                reason = self._delete_block_reason(id, session)
                if reason:
                    raise ServiceError(reason)
                item.is_deleted = True
                SupplierDao.edit_one(item, session)
                record_action(session, actor_login, id, SupplierDeleted.for_delete(item, session))
                session.commit()
                return True
        except ServiceError:
            raise
        except Exception as e:
            print(f"[SupplierService][delete_one][ERROR] {e}")
            return False
