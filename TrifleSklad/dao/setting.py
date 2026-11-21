from typing import Dict, Optional

from sqlmodel import Session, delete, select

from TrifleSklad.models import SystemSetting
from TrifleSklad.utils.clock import now_local


class SettingDao:
    @staticmethod
    def get_all(session: Session) -> Dict[str, SystemSetting]:
        rows = session.exec(select(SystemSetting)).all()
        return {row.key: row for row in rows}

    @staticmethod
    def get_by_key(key: str, session: Session) -> Optional[SystemSetting]:
        return session.exec(select(SystemSetting).where(SystemSetting.key == key)).one_or_none()

    @staticmethod
    def upsert(
        key: str,
        value: str,
        updated_by: Optional[str],
        session: Session,
    ) -> SystemSetting:
        existing = SettingDao.get_by_key(key, session)
        now = now_local()
        if existing is not None:
            existing.value = value
            existing.updated_at = now
            existing.updated_by = updated_by
            session.add(existing)
            return existing
        created = SystemSetting(
            key=key,
            value=value,
            updated_at=now,
            updated_by=updated_by,
        )
        session.add(created)
        return created

    @staticmethod
    def delete_all(session: Session) -> None:
        session.exec(delete(SystemSetting))
