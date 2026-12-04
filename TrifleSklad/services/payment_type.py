from typing import List, Optional, Sequence, Tuple

import reflex as rx

from TrifleSklad.audit import record_action
from TrifleSklad.audit.actions.payment_type import PaymentTypeCreated, PaymentTypeDeleted, PaymentTypeUpdated
from TrifleSklad.dao.payment_type import PaymentTypeDao
from TrifleSklad.models import PaymentType
from TrifleSklad.services._catalog_helpers import format_reasons_message
from TrifleSklad.services.catalog_dto import PaymentTypeRow
from TrifleSklad.services.errors import ServiceError


class PaymentTypeService:
    def get_list_items(self) -> Sequence[PaymentType]:
        try:
            with rx.session() as session:
                items = PaymentTypeDao.get_all(session)
                session.expunge_all()
                return items
        except Exception as e:
            print(f"[PaymentTypeService][get_list_items][ERROR] {e}")
            raise

    def get_list_with_stats(self) -> List[PaymentTypeRow]:
        try:
            with rx.session() as session:
                items = PaymentTypeDao.get_all(session)
                counts = PaymentTypeDao.get_admissions_counts(session)
                return [
                    PaymentTypeRow(
                        id=item.id,
                        title=item.title,
                        description=item.description or "",
                        is_default=bool(item.is_default),
                        admissions_count=counts.get(item.id, 0),
                    )
                    for item in items
                ]
        except Exception as e:
            print(f"[PaymentTypeService][get_list_with_stats][ERROR] {e}")
            raise

    def get_by_id(self, id: int) -> Optional[PaymentType]:
        try:
            with rx.session() as session:
                item = PaymentTypeDao.get_by_id(id, session)
                if item is not None:
                    session.expunge(item)
                return item
        except Exception as e:
            print(f"[PaymentTypeService][get_by_id][ERROR] {e}")
            raise

    @staticmethod
    def _delete_block_reason(payment_type_id: int, item: PaymentType, session) -> str:
        reasons: List[str] = []
        if item.is_default:
            reasons.append("тип оплати обрано за замовчуванням для рухів")
        adm_cnt = PaymentTypeDao.count_active_admissions(session, payment_type_id)
        if adm_cnt > 0:
            reasons.append(f"використовується у нескасованих постачаннях — {adm_cnt}")
        post_cnt = PaymentTypeDao.count_active_postings(session, payment_type_id)
        if post_cnt > 0:
            reasons.append(f"використовується у нескасованих оприбуткуваннях — {post_cnt}")
        return format_reasons_message("Неможливо видалити тип оплати", reasons)

    def can_delete(self, payment_type_id: int) -> Tuple[bool, str]:
        try:
            with rx.session() as session:
                item = PaymentTypeDao.get_by_id(payment_type_id, session)
                if item is None:
                    return False, "Тип оплати не знайдено."
                reason = self._delete_block_reason(payment_type_id, item, session)
                return (reason == "", reason)
        except Exception as e:
            print(f"[PaymentTypeService][can_delete][ERROR] {e}")
            raise

    def add_one(self, item: PaymentType, actor_login: str) -> PaymentType:
        try:
            with rx.session() as session:
                if PaymentTypeDao.exists_by_title(item.title, session):
                    raise ServiceError("Тип оплати з такою назвою вже існує!")
                if item.is_default:
                    PaymentTypeDao.clear_default(session)
                PaymentTypeDao.add_one(item, session)
                session.flush()
                record_action(session, actor_login, item.id, PaymentTypeCreated.for_create(item, session))
                session.commit()
                session.refresh(item)
                session.expunge(item)
                return item
        except ServiceError:
            raise
        except Exception as e:
            print(f"[PaymentTypeService][add_one][ERROR] {e}")
            raise

    def edit_one(self, item: PaymentType, actor_login: str) -> PaymentType:
        try:
            with rx.session() as session:
                if PaymentTypeDao.exists_by_title(item.title, session, exclude_id=item.id):
                    raise ServiceError("Тип оплати з такою назвою вже існує!")
                old_snapshot = PaymentTypeUpdated.snapshot(PaymentTypeDao.get_by_id(item.id, session))
                if item.is_default:
                    PaymentTypeDao.clear_default(session, exclude_id=item.id)
                merged = PaymentTypeDao.edit_one(item, session)
                record_action(
                    session, actor_login, item.id, PaymentTypeUpdated.from_diff(old_snapshot, merged, session)
                )
                session.commit()
                session.refresh(merged)
                session.expunge(merged)
                return merged
        except ServiceError:
            raise
        except Exception as e:
            print(f"[PaymentTypeService][edit_one][ERROR] {e}")
            raise

    def delete_one(self, id: int, actor_login: str) -> bool:
        try:
            with rx.session() as session:
                item = PaymentTypeDao.get_by_id(id, session)
                if item is None:
                    return False
                reason = self._delete_block_reason(id, item, session)
                if reason:
                    raise ServiceError(reason)
                item.is_deleted = True
                PaymentTypeDao.edit_one(item, session)
                record_action(session, actor_login, id, PaymentTypeDeleted.for_delete(item, session))
                session.commit()
                return True
        except ServiceError:
            raise
        except Exception as e:
            print(f"[PaymentTypeService][delete_one][ERROR] {e}")
            return False
