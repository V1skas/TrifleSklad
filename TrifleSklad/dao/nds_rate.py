from typing import Dict, Optional, Sequence

from sqlmodel import Session, func, select, update

from TrifleSklad.declared import MovementsStatus
from TrifleSklad.models import Admission, Movement, NDSRate, Posting


class NdsRateDao:
    @staticmethod
    def get_all(session: Session, with_del: bool = False) -> Sequence[NDSRate]:
        statement = select(NDSRate)
        if not with_del:
            statement = statement.where(NDSRate.is_deleted == False)
        statement = statement.order_by(NDSRate.is_default.desc(), func.lower(NDSRate.title).asc())
        return session.exec(statement).all()

    @staticmethod
    def get_by_id(id: int, session: Session, with_del: bool = False) -> Optional[NDSRate]:
        statement = select(NDSRate).where(NDSRate.id == id)
        if not with_del:
            statement = statement.where(NDSRate.is_deleted == False)
        return session.exec(statement).one_or_none()

    @staticmethod
    def get_default_id(session: Session) -> Optional[int]:
        statement = (
            select(NDSRate.id)
            .where(NDSRate.is_default == True)
            .where(NDSRate.is_deleted == False)
        )
        return session.exec(statement).first()

    @staticmethod
    def exists_by_title(title: str, session: Session, exclude_id: Optional[int] = None) -> bool:
        statement = (
            select(NDSRate)
            .where(NDSRate.title == title)
            .where(NDSRate.is_deleted == False)
        )
        if exclude_id is not None:
            statement = statement.where(NDSRate.id != exclude_id)
        return session.exec(statement).one_or_none() is not None

    @staticmethod
    def clear_default(session: Session, exclude_id: Optional[int] = None) -> None:
        statement = update(NDSRate).where(NDSRate.is_deleted == False)
        if exclude_id is not None:
            statement = statement.where(NDSRate.id != exclude_id)
        session.exec(statement.values(is_default=False))

    @staticmethod
    def get_admissions_counts(session: Session) -> Dict[int, int]:
        rows = session.exec(
            select(Admission.id_nds_rate, func.count(Admission.id))
            .join(Movement, Movement.id == Admission.id)
            .where(Admission.id_nds_rate.is_not(None))
            .where(Movement.status != MovementsStatus.CANCELED)
            .group_by(Admission.id_nds_rate)
        ).all()
        return {int(nds_id): int(cnt or 0) for nds_id, cnt in rows if nds_id is not None}

    @staticmethod
    def count_active_admissions(session: Session, nds_rate_id: int) -> int:
        return int(
            session.exec(
                select(func.count(Admission.id))
                .join(Movement, Movement.id == Admission.id)
                .where(Admission.id_nds_rate == nds_rate_id)
                .where(Movement.status != MovementsStatus.CANCELED)
            ).one()
            or 0
        )

    @staticmethod
    def count_active_postings(session: Session, nds_rate_id: int) -> int:
        return int(
            session.exec(
                select(func.count(Posting.id))
                .join(Movement, Movement.id == Posting.id)
                .where(Posting.id_nds_rate == nds_rate_id)
                .where(Movement.status != MovementsStatus.CANCELED)
            ).one()
            or 0
        )

    @staticmethod
    def add_one(item: NDSRate, session: Session) -> NDSRate:
        session.add(item)
        return item

    @staticmethod
    def edit_one(item: NDSRate, session: Session) -> NDSRate:
        return session.merge(item)
