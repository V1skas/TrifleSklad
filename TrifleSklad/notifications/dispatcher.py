import importlib
from typing import Dict, List, Tuple

from TrifleSklad.notifications.base import (
    ChannelSpec,
    DispatchResult,
    NotificationChannel,
    NotificationMessage,
)
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.setting import SettingsService

# Реєстр каналів сповіщень. Модулі транспортів НЕ імпортуються на старті —
# кожен підвантажується ліниво лише тоді, коли відповідне налаштування увімкнене.
REGISTERED_CHANNELS: Tuple[ChannelSpec, ...] = (
    ChannelSpec(
        channel_id="telegram",
        enabled_setting_key="telegram_enabled",
        module_path="TrifleSklad.notifications.channels.telegram",
        class_name="TelegramChannel",
    ),
)


class NotificationDispatcher:
    _loaded_channels: Dict[str, NotificationChannel] = {}

    @classmethod
    def reset_loaded(cls) -> None:
        cls._loaded_channels.clear()

    @classmethod
    def has_enabled_channels(cls) -> bool:
        return any(
            SettingsService.get_bool(spec.enabled_setting_key)
            for spec in REGISTERED_CHANNELS
        )

    @classmethod
    def _get_channel(cls, spec: ChannelSpec) -> NotificationChannel:
        cached = cls._loaded_channels.get(spec.channel_id)
        if cached is not None:
            return cached
        module = importlib.import_module(spec.module_path)
        channel_cls = getattr(module, spec.class_name)
        instance: NotificationChannel = channel_cls()
        cls._loaded_channels[spec.channel_id] = instance
        return instance

    @classmethod
    def send(cls, message: NotificationMessage) -> DispatchResult:
        enabled_specs: List[ChannelSpec] = [
            spec
            for spec in REGISTERED_CHANNELS
            if SettingsService.get_bool(spec.enabled_setting_key)
        ]
        if not enabled_specs:
            raise ServiceError("Канали сповіщень вимкнено. Зверніться до адміністратора.")

        result = DispatchResult()
        for spec in enabled_specs:
            try:
                channel = cls._get_channel(spec)
                if not channel.is_configured():
                    result.errors[spec.channel_id] = (
                        f"Канал «{spec.channel_id}» увімкнено, але не налаштовано повністю."
                    )
                    continue
                channel.send(message)
                result.sent_channels.append(spec.channel_id)
            except Exception as e:
                print(f"[NotificationDispatcher][send][ERROR] channel={spec.channel_id}: {e}")
                result.errors[spec.channel_id] = str(e)

        return result
