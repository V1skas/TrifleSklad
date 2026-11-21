from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Dict, List


@dataclass(frozen=True)
class NotificationMessage:
    title: str
    body: str
    metadata: Dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ChannelSpec:
    channel_id: str
    enabled_setting_key: str
    module_path: str
    class_name: str


@dataclass
class DispatchResult:
    sent_channels: List[str] = field(default_factory=list)
    errors: Dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return bool(self.sent_channels)


class NotificationChannel(ABC):
    channel_id: str = ""

    @abstractmethod
    def is_configured(self) -> bool:
        """Перевіряє, чи заповнені необхідні налаштування для відправки."""

    @abstractmethod
    def send(self, message: NotificationMessage) -> None:
        """Надсилає повідомлення через конкретний канал транспорту."""
