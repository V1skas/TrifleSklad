from typing import Dict, Optional

import reflex as rx

from TrifleSklad.dao.user import UserDao
from TrifleSklad.models import User
from TrifleSklad.notifications import (
    DispatchResult,
    NotificationDispatcher,
    NotificationMessage,
)
from TrifleSklad.services.errors import ServiceError


class FeedbackService:
    @staticmethod
    def build_sender_metadata(actor_login: str, user: Optional[User]) -> Dict[str, str]:
        worker = user.worker if user is not None else None
        fio = worker.fio.strip() if worker is not None and worker.fio else ""

        metadata: Dict[str, str] = {
            "Відправник": fio or actor_login,
        }

        if worker is not None:
            if worker.position and worker.position.strip():
                metadata["Посада"] = worker.position.strip()
            if worker.phone_number and worker.phone_number.strip():
                metadata["Телефон"] = worker.phone_number.strip()
            if worker.email and worker.email.strip():
                metadata["Пошта"] = worker.email.strip()

        return metadata

    @classmethod
    def send_feedback(cls, actor_login: str, text: str) -> DispatchResult:
        clean_text = (text or "").strip()
        if not clean_text:
            raise ServiceError("Введіть текст повідомлення!")

        with rx.session() as session:
            user = UserDao.get_by_login_with_relationships(actor_login, session)
            metadata = cls.build_sender_metadata(actor_login, user)

        result = NotificationDispatcher.send(
            NotificationMessage(
                title="Зворотний зв'язок (TrifleSklad)",
                body=clean_text,
                metadata=metadata,
            )
        )
        if not result.ok:
            raise ServiceError(
                "Не вдалося надіслати повідомлення. Перевірте налаштування каналів сповіщень."
            )
        return result
