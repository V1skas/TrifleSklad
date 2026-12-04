from typing import List, Optional, Sequence, Tuple

import reflex as rx

from TrifleSklad.audit import record_action
from TrifleSklad.audit.actions.nds_rate import NdsRateCreated, NdsRateDeleted, NdsRateUpdated
from TrifleSklad.dao.nds_rate import NdsRateDao
from TrifleSklad.declared import format_amount
from TrifleSklad.models import NDSRate
from TrifleSklad.services._catalog_helpers import format_reasons_message
from TrifleSklad.services.catalog_dto import NdsRateRow
from TrifleSklad.services.errors import ServiceError


class NdsRateService:
    def get_list_items(self) -> Sequence[NDSRate]:
        try:
            with rx.session() as session:
                items = NdsRateDao.get_all(session)
                session.expunge_all()
                return items
        except Exception as e:
            print(f"[NdsRateService][get_list_items][ERROR] {e}")
            raise

    def get_list_with_stats(self) -> List[NdsRateRow]:
        try:
            with rx.session() as session:
                items = NdsRateDao.get_all(session)
                counts = NdsRateDao.get_admissions_counts(session)
                return [
                    NdsRateRow(
                        id=item.id,
                        title=item.title,
                        rate=float(item.rate or 0.0),
                        rate_label=format_amount(item.rate),
                        description=item.description or "",
                        is_default=bool(item.is_default),
                        admissions_count=counts.get(item.id, 0),
                    )
                    for item in items
                ]
        except Exception as e:
            print(f"[NdsRateService][get_list_with_stats][ERROR] {e}")
            raise

    def get_by_id(self, id: int) -> Optional[NDSRate]:
        try:
            with rx.session() as session:
                item = NdsRateDao.get_by_id(id, session)
                if item is not None:
                    session.expunge(item)
                return item
        except Exception as e:
            print(f"[NdsRateService][get_by_id][ERROR] {e}")
            raise

    @staticmethod
    def _delete_block_reason(nds_rate_id: int, item: NDSRate, session) -> str:
        reasons: List[str] = []
        if item.is_default:
            reasons.append("ставку ПДВ обрано за замовчуванням для рухів")
        adm_cnt = NdsRateDao.count_active_admissions(session, nds_rate_id)
        if adm_cnt > 0:
            reasons.append(f"використовується у нескасованих постачаннях — {adm_cnt}")
        post_cnt = NdsRateDao.count_active_postings(session, nds_rate_id)
        if post_cnt > 0:
            reasons.append(f"використовується у нескасованих оприбуткуваннях — {post_cnt}")
        return format_reasons_message("Неможливо видалити ставку ПДВ", reasons)

    def can_delete(self, nds_rate_id: int) -> Tuple[bool, str]:
        try:
            with rx.session() as session:
                item = NdsRateDao.get_by_id(nds_rate_id, session)
                if item is None:
                    return False, "Ставку ПДВ не знайдено."
                reason = self._delete_block_reason(nds_rate_id, item, session)
                return (reason == "", reason)
        except Exception as e:
            print(f"[NdsRateService][can_delete][ERROR] {e}")
            raise

    def add_one(self, item: NDSRate, actor_login: str) -> NDSRate:
        try:
            with rx.session() as session:
                if NdsRateDao.exists_by_title(item.title, session):
                    raise ServiceError("Ставка ПДВ з такою назвою вже існує!")
                if item.is_default:
                    NdsRateDao.clear_default(session)
                NdsRateDao.add_one(item, session)
                session.flush()
                record_action(session, actor_login, item.id, NdsRateCreated.for_create(item, session))
                session.commit()
                session.refresh(item)
                session.expunge(item)
                return item
        except ServiceError:
            raise
        except Exception as e:
            print(f"[NdsRateService][add_one][ERROR] {e}")
            raise

    def edit_one(self, item: NDSRate, actor_login: str) -> NDSRate:
        try:
            with rx.session() as session:
                if NdsRateDao.exists_by_title(item.title, session, exclude_id=item.id):
                    raise ServiceError("Ставка ПДВ з такою назвою вже існує!")
                old_snapshot = NdsRateUpdated.snapshot(NdsRateDao.get_by_id(item.id, session))
                if item.is_default:
                    NdsRateDao.clear_default(session, exclude_id=item.id)
                merged = NdsRateDao.edit_one(item, session)
                record_action(session, actor_login, item.id, NdsRateUpdated.from_diff(old_snapshot, merged, session))
                session.commit()
                session.refresh(merged)
                session.expunge(merged)
                return merged
        except ServiceError:
            raise
        except Exception as e:
            print(f"[NdsRateService][edit_one][ERROR] {e}")
            raise

    def delete_one(self, id: int, actor_login: str) -> bool:
        try:
            with rx.session() as session:
                item = NdsRateDao.get_by_id(id, session)
                if item is None:
                    return False
                reason = self._delete_block_reason(id, item, session)
                if reason:
                    raise ServiceError(reason)
                item.is_deleted = True
                NdsRateDao.edit_one(item, session)
                record_action(session, actor_login, id, NdsRateDeleted.for_delete(item, session))
                session.commit()
                return True
        except ServiceError:
            raise
        except Exception as e:
            print(f"[NdsRateService][delete_one][ERROR] {e}")
            return False
