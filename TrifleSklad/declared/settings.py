from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Dict, Optional, Tuple

from TrifleSklad.declared.enums import (
    MOVEMENT_FULL_EDIT_WINDOW_DAYS,
    SESSION_TIMEOUT_MINUTES,
)
from TrifleSklad.services.errors import ServiceError


class SettingType(StrEnum):
    INT = "int"
    BOOL = "bool"
    STR = "str"
    SECRET = "secret"
    SELECT = "select"


@dataclass(frozen=True)
class SettingSpec:
    key: str
    group: str
    title: str
    description: str
    value_type: SettingType
    default: Any
    min_value: Optional[int] = None
    max_value: Optional[int] = None
    options: Optional[Tuple[Tuple[str, str], ...]] = None
    requires_restart: bool = False


SETTINGS_SPECS: Tuple[SettingSpec, ...] = (
    # Безпека та регламент
    SettingSpec(
        key="session_timeout_minutes",
        group="security",
        title="Час бездіяльності сесії (хв)",
        description="Кількість хвилин неактивності, після якої токен сесії стає недійсним і користувача буде розлоговано (від 5 до 43200).",
        value_type=SettingType.INT,
        default=SESSION_TIMEOUT_MINUTES,
        min_value=5,
        max_value=43200,
    ),
    SettingSpec(
        key="movement_full_edit_window_days",
        group="security",
        title="Вікно повного редагування рухів (днів)",
        description="Кількість днів від дати руху, протягом яких дозволено повне редагування шапки та складу одиниць ТМЦ (0 — лише в день руху).",
        value_type=SettingType.INT,
        default=MOVEMENT_FULL_EDIT_WINDOW_DAYS,
        min_value=0,
        max_value=3650,
    ),
    SettingSpec(
        key="audit_unit_lines_limit",
        group="security",
        title="Поріг деталізації одиниць в аудит-лозі",
        description="Максимальна кількість змінених одиниць ТМЦ в одному русі, для якої аудит записує поштучний перелік замість агрегату.",
        value_type=SettingType.INT,
        default=50,
        min_value=1,
        max_value=1000,
    ),
    # Пагінація списків
    SettingSpec(
        key="default_page_size",
        group="pagination",
        title="Розмір сторінки списків",
        description="Кількість записів на одній сторінці в списках рухів, каталогу ТМЦ, заявок та звітів (від 5 до 200).",
        value_type=SettingType.INT,
        default=20,
        min_value=5,
        max_value=200,
    ),
    SettingSpec(
        key="selector_page_size",
        group="pagination",
        title="Розмір порції в діалозі вибору ТМЦ",
        description="Кількість одиниць ТМЦ, що підвантажується за один раз у діалозі вибору ТМЦ при оформленні рухів (від 5 до 200).",
        value_type=SettingType.INT,
        default=30,
        min_value=5,
        max_value=200,
    ),
    # Пошта (SMTP)
    SettingSpec(
        key="smtp_enabled",
        group="smtp",
        title="Увімкнути відправку пошти (SMTP)",
        description="Активація параметрів SMTP для запланованих поштових сповіщень системи.",
        value_type=SettingType.BOOL,
        default=False,
    ),
    SettingSpec(
        key="smtp_host",
        group="smtp",
        title="SMTP-сервер (хост)",
        description="Адреса поштового сервера, наприклад smtp.example.com.",
        value_type=SettingType.STR,
        default="",
    ),
    SettingSpec(
        key="smtp_port",
        group="smtp",
        title="SMTP-порт",
        description="Порт підключення до SMTP-сервера (зазвичай 587 для STARTTLS, 465 для SSL/TLS, 25 без шифрування).",
        value_type=SettingType.INT,
        default=587,
        min_value=1,
        max_value=65535,
    ),
    SettingSpec(
        key="smtp_security",
        group="smtp",
        title="Шифрування з'єднання",
        description="Протокол захисту з'єднання з поштовим сервером.",
        value_type=SettingType.SELECT,
        default="tls",
        options=(
            ("none", "Без шифрування"),
            ("tls", "STARTTLS"),
            ("ssl", "SSL/TLS"),
        ),
    ),
    SettingSpec(
        key="smtp_username",
        group="smtp",
        title="Логін (користувач SMTP)",
        description="Обліковий запис для авторизації на SMTP-сервері.",
        value_type=SettingType.STR,
        default="",
    ),
    SettingSpec(
        key="smtp_password",
        group="smtp",
        title="Пароль SMTP",
        description="Пароль або пароль застосунку для авторизації на SMTP-сервері.",
        value_type=SettingType.SECRET,
        default="",
    ),
    SettingSpec(
        key="smtp_from_email",
        group="smtp",
        title="Email відправника",
        description="Адреса, яка підставлятиметься у поле «Від кого» (From) вихідних листів.",
        value_type=SettingType.STR,
        default="",
    ),
    # Telegram
    SettingSpec(
        key="telegram_enabled",
        group="telegram",
        title="Увімкнути сповіщення в Telegram",
        description="Активація параметрів Telegram-бота для запланованих сповіщень системи.",
        value_type=SettingType.BOOL,
        default=False,
    ),
    SettingSpec(
        key="telegram_bot_token",
        group="telegram",
        title="Токен Telegram-бота",
        description="Секретний токен бота, отриманий від @BotFather.",
        value_type=SettingType.SECRET,
        default="",
    ),
    SettingSpec(
        key="telegram_chat_id",
        group="telegram",
        title="Chat ID за замовчуванням",
        description="Ідентифікатор чату, групи або каналу для доставки повідомлень (наприклад, -1001234567890).",
        value_type=SettingType.STR,
        default="",
    ),
)

SETTINGS_BY_KEY: Dict[str, SettingSpec] = {spec.key: spec for spec in SETTINGS_SPECS}


def serialize_setting(spec: SettingSpec, value: Any) -> str:
    if spec.value_type == SettingType.BOOL:
        return "true" if bool(value) else "false"
    if spec.value_type == SettingType.INT:
        return str(int(value))
    return "" if value is None else str(value)


def parse_setting(spec: SettingSpec, raw: Any) -> Any:
    if spec.value_type == SettingType.INT:
        if isinstance(raw, bool):
            raise ServiceError(f"Параметр «{spec.title}» має бути цілим числом.")
        if isinstance(raw, int):
            val = raw
        else:
            text = "" if raw is None else str(raw).strip()
            if not text:
                raise ServiceError(f"Вкажіть значення для параметра «{spec.title}».")
            try:
                val = int(text)
            except ValueError:
                raise ServiceError(f"Параметр «{spec.title}» має бути цілим числом.")
        if spec.min_value is not None and val < spec.min_value:
            raise ServiceError(
                f"Параметр «{spec.title}» не може бути меншим за {spec.min_value}."
            )
        if spec.max_value is not None and val > spec.max_value:
            raise ServiceError(
                f"Параметр «{spec.title}» не може бути більшим за {spec.max_value}."
            )
        return val

    if spec.value_type == SettingType.BOOL:
        if isinstance(raw, bool):
            return raw
        text = "" if raw is None else str(raw).strip().lower()
        if text in ("true", "1", "yes", "on"):
            return True
        if text in ("false", "0", "no", "off", ""):
            return False
        raise ServiceError(f"Некоректне булеве значення для параметра «{spec.title}».")

    if spec.value_type == SettingType.SELECT:
        val = "" if raw is None else str(raw).strip()
        allowed = {opt[0] for opt in (spec.options or ())}
        if val not in allowed:
            raise ServiceError(f"Недопустиме значення для параметра «{spec.title}».")
        return val

    if spec.value_type == SettingType.SECRET:
        return "" if raw is None else str(raw)

    # SettingType.STR
    return "" if raw is None else str(raw).strip()
