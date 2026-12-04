from typing import Dict, Optional, Sequence

from sqlmodel import Session, func, select, update

from TrifleSklad.declared import MovementsStatus
from TrifleSklad.models import Admission, Movement, PaymentType, Posting


class PaymentTypeDao:
    @staticmethod
    def get_all(session: Session, with_del: bool = False) -> Sequence[PaymentType]:
        statement = select(PaymentType)
        if not with_del:
            statement = statement.where(PaymentType.is_deleted == False)
        statement = statement.order_by(PaymentType.is_default.desc(), func.lower(PaymentType.title).asc())
        return session.exec(statement).all()

    @staticmethod
    def get_by_id(id: int, session: Session, with_del: bool = False) -> Optional[PaymentType]:
        statement = select(PaymentType).where(PaymentType.id == id)
        if not with_del:
            statement = statement.where(PaymentType.is_deleted == False)
        return session.exec(statement).one_or_none()

    @staticmethod
    def get_default_id(session: Session) -> Optional[int]:
        statement = (
            select(PaymentType.id)
            .where(PaymentType.is_default == True)
            .where(PaymentType.is_deleted == False)
        )
        return session.exec(statement).first()

    @staticmethod
    def exists_by_title(title: str, session: Session, exclude_id: Optional[int] = None) -> bool:
        statement = (
            select(PaymentType)
            .where(PaymentType.title == title)
            .where(PaymentType.is_deleted == False)
        )
        if exclude_id is not None:
            statement = statement.where(PaymentType.id != exclude_id)
        return session.exec(statement).one_or_none() is not None

    @staticmethod
    def clear_default(session: Session, exclude_id: Optional[int] = None) -> None:
        statement = update(PaymentType).where(PaymentType.is_deleted == False)
        if exclude_id is not None:
            statement = statement.where(PaymentType.id != exclude_id)
        session.exec(statement.values(is_default=False))

    @staticmethod
    def get_admissions_counts(session: Session) -> Dict[int, int]:
        rows = session.exec(
            select(Admission.id_payment_type, func.count(Admission.id))
            .join(Movement, Movement.id == Admission.id)
            .where(Movement.status != MovementsStatus.CANCELED)
            .group_by(Admission.id_payment_type)
        ).all()
        return {int(pt_id): int(cnt or 0) for pt_id, cnt in rows if pt_id is not None}

    @staticmethod
    def count_active_admissions(session: Session, payment_type_id: int) -> int:
        return int(
            session.exec(
                select(func.count(Admission.id))
                .join(Movement, Movement.id == Admission.id)
                .where(Admission.id_payment_type == payment_type_id)
                .where(Movement.status != MovementsStatus.CANCELED)
            ).one()
            or 0
        )

    @staticmethod
    def count_active_postings(session: Session, payment_type_id: int) -> int:
        return int(
            session.exec(
                select(func.count(Posting.id))
                .join(Movement, Movement.id == Posting.id)
                .where(Posting.id_payment_type == payment_type_id)
                .where(Movement.status != MovementsStatus.CANCELED)
            ).one()
            or 0
        )

    @staticmethod
    def add_one(item: PaymentType, session: Session) -> PaymentType:
        session.add(item)
        return item

    @staticmethod
    def edit_one(item: PaymentType, session: Session) -> PaymentType:
        return session.merge(item)
