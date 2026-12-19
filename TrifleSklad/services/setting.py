import threading
import time
from typing import Any, Dict, List, Optional

import reflex as rx

from TrifleSklad.dao.setting import SettingDao
from TrifleSklad.declared.settings import (
    SETTINGS_BY_KEY,
    SETTINGS_SPECS,
    parse_setting,
    serialize_setting,
)
from TrifleSklad.services.errors import ServiceError


class SettingsService:
    _lock = threading.RLock()
    _cache: Optional[Dict[str, Any]] = None
    _loaded_at: float = 0.0
    _TTL_SECONDS: float = 60.0

    @classmethod
    def invalidate_cache(cls) -> None:
        with cls._lock:
            cls._cache = None
            cls._loaded_at = 0.0

    @classmethod
    def _defaults_map(cls) -> Dict[str, Any]:
        return {spec.key: spec.default for spec in SETTINGS_SPECS}

    @classmethod
    def _load_all_typed(cls, session=None) -> Dict[str, Any]:
        now_mono = time.monotonic()
        with cls._lock:
            if cls._cache is not None and (now_mono - cls._loaded_at) < cls._TTL_SECONDS:
                return dict(cls._cache)

            values = cls._defaults_map()
            try:
                if session is not None:
                    rows = SettingDao.get_all(session)
                else:
                    with rx.session() as local_session:
                        rows = SettingDao.get_all(local_session)
                for key, spec in SETTINGS_BY_KEY.items():
                    row = rows.get(key)
                    if row is None:
                        continue
                    try:
                        values[key] = parse_setting(spec, row.value)
                    except ServiceError:
                        values[key] = spec.default
                cls._cache = dict(values)
                cls._loaded_at = time.monotonic()
            except Exception as e:
                # У тестах без таблиці або на ранньому старті повертаємо дефолти,
                # але не кешуємо аварійний стан.
                print(f"[SettingsService][_load_all_typed][WARN] {e}")
                return values

            return dict(cls._cache)

    @classmethod
    def get(cls, key: str, *, session=None) -> Any:
        spec = SETTINGS_BY_KEY.get(key)
        if spec is None:
            raise KeyError(f"Unknown setting key: {key}")
        values = cls._load_all_typed(session=session)
        return values.get(key, spec.default)

    @classmethod
    def get_int(cls, key: str, *, session=None) -> int:
        return int(cls.get(key, session=session))

    @classmethod
    def get_bool(cls, key: str, *, session=None) -> bool:
        return bool(cls.get(key, session=session))

    @classmethod
    def get_str(cls, key: str, *, session=None) -> str:
        val = cls.get(key, session=session)
        return "" if val is None else str(val)

    @classmethod
    def get_all_raw(cls) -> Dict[str, str]:
        values = cls._load_all_typed()
        return {
            spec.key: serialize_setting(spec, values.get(spec.key, spec.default))
            for spec in SETTINGS_SPECS
        }

    @classmethod
    def save_many(
        cls,
        raw_values: Dict[str, Any],
        actor_login: Optional[str] = None,
    ) -> List[str]:
        """Валідує й зберігає передані налаштування в одній транзакції.
        Повертає список ключів із `requires_restart=True`, значення яких змінилися."""
        parsed: Dict[str, Any] = {}
        for key, raw in raw_values.items():
            spec = SETTINGS_BY_KEY.get(key)
            if spec is None:
                continue
            parsed[key] = parse_setting(spec, raw)

        current = cls._load_all_typed()
        effective = {**current, **parsed}

        if effective.get("smtp_enabled") and not str(effective.get("smtp_host", "")).strip():
            raise ServiceError("Вкажіть SMTP-сервер (хост), якщо відправка пошти увімкнена.")

        if effective.get("telegram_enabled") and not str(effective.get("telegram_bot_token", "")).strip():
            raise ServiceError("Вкажіть токен Telegram-бота, якщо сповіщення в Telegram увімкнено.")

        restart_changed: List[str] = []
        try:
            with rx.session() as session:
                existing_rows = SettingDao.get_all(session)
                for key, new_val in parsed.items():
                    spec = SETTINGS_BY_KEY[key]
                    old_row = existing_rows.get(key)
                    if old_row is None:
                        old_val = spec.default
                    else:
                        try:
                            old_val = parse_setting(spec, old_row.value)
                        except ServiceError:
                            old_val = spec.default

                    if spec.requires_restart and new_val != old_val:
                        restart_changed.append(key)

                    SettingDao.upsert(
                        key=key,
                        value=serialize_setting(spec, new_val),
                        updated_by=actor_login,
                        session=session,
                    )
                session.commit()
        except ServiceError:
            raise
        except Exception as e:
            print(f"[SettingsService][save_many][ERROR] {e}")
            raise

        cls.invalidate_cache()
        return restart_changed

    @classmethod
    def reset_to_defaults(cls, actor_login: Optional[str] = None) -> List[str]:
        """Скидає всі збережені налаштування до значень за замовчуванням.
        Повертає список ключів із `requires_restart=True`, які відрізнялися від дефолту."""
        restart_changed: List[str] = []
        try:
            with rx.session() as session:
                existing_rows = SettingDao.get_all(session)
                for spec in SETTINGS_SPECS:
                    if not spec.requires_restart:
                        continue
                    old_row = existing_rows.get(spec.key)
                    if old_row is None:
                        continue
                    try:
                        old_val = parse_setting(spec, old_row.value)
                    except ServiceError:
                        old_val = spec.default
                    if old_val != spec.default:
                        restart_changed.append(spec.key)

                SettingDao.delete_all(session)
                session.commit()
        except Exception as e:
            print(f"[SettingsService][reset_to_defaults][ERROR] {e}")
            raise

        cls.invalidate_cache()
        return restart_changed
