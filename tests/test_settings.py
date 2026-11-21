"""Тести глобальних налаштувань системи (TS-66)."""

from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from sqlmodel import select

from TrifleSklad.audit.labels import diff_unit_lines, snapshot_unit_rows
from TrifleSklad.declared import MovementsType
from TrifleSklad.declared.settings import SETTINGS_SPECS
from TrifleSklad.models import SystemSetting
from TrifleSklad.services import auth as auth_module
from TrifleSklad.services import movement_edit as movement_edit_module
from TrifleSklad.services import setting as setting_service_module
from TrifleSklad.services.auth import AuthService
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.movement_edit import MovementEditService
from TrifleSklad.services.setting import SettingsService
from tests.conftest import grant, make_movement, make_unit


@pytest.fixture(autouse=True)
def _clean_settings_cache():
    SettingsService.invalidate_cache()
    yield
    SettingsService.invalidate_cache()


def test_defaults_when_db_empty(session, rx_session):
    assert SettingsService.get_int("session_timeout_minutes") == 60
    assert SettingsService.get_int("movement_full_edit_window_days") == 30
    assert SettingsService.get_int("audit_unit_lines_limit") == 50
    assert SettingsService.get_int("default_page_size") == 20
    assert SettingsService.get_int("selector_page_size") == 30
    assert SettingsService.get_bool("smtp_enabled") is False
    assert SettingsService.get_int("smtp_port") == 587
    assert SettingsService.get_str("smtp_security") == "tls"
    assert SettingsService.get_bool("telegram_enabled") is False

    raw = SettingsService.get_all_raw()
    assert raw["session_timeout_minutes"] == "60"
    assert raw["smtp_enabled"] == "false"
    assert raw["smtp_security"] == "tls"


def test_save_and_read_all_types_with_cache_invalidation(session, rx_session):
    # Прогріваємо кеш дефолтами.
    assert SettingsService.get_int("default_page_size") == 20

    restart_keys = SettingsService.save_many(
        {
            "session_timeout_minutes": "120",
            "movement_full_edit_window_days": "14",
            "audit_unit_lines_limit": "25",
            "default_page_size": "50",
            "selector_page_size": "40",
            "smtp_enabled": True,
            "smtp_host": "smtp.example.com",
            "smtp_port": "465",
            "smtp_security": "ssl",
            "smtp_username": "mailer",
            "smtp_password": "secret-password",
            "smtp_from_email": "noreply@example.com",
            "telegram_enabled": True,
            "telegram_bot_token": "123:ABC",
            "telegram_chat_id": "-100999",
        },
        actor_login="admin",
    )

    assert restart_keys == []
    # Кеш має інвалідуватися миттєво без очікування TTL.
    assert SettingsService.get_int("session_timeout_minutes") == 120
    assert SettingsService.get_int("movement_full_edit_window_days") == 14
    assert SettingsService.get_int("audit_unit_lines_limit") == 25
    assert SettingsService.get_int("default_page_size") == 50
    assert SettingsService.get_int("selector_page_size") == 40
    assert SettingsService.get_bool("smtp_enabled") is True
    assert SettingsService.get_str("smtp_host") == "smtp.example.com"
    assert SettingsService.get_int("smtp_port") == 465
    assert SettingsService.get_str("smtp_security") == "ssl"
    assert SettingsService.get_str("smtp_username") == "mailer"
    assert SettingsService.get_str("smtp_password") == "secret-password"
    assert SettingsService.get_str("smtp_from_email") == "noreply@example.com"
    assert SettingsService.get_bool("telegram_enabled") is True
    assert SettingsService.get_str("telegram_bot_token") == "123:ABC"
    assert SettingsService.get_str("telegram_chat_id") == "-100999"

    raw = SettingsService.get_all_raw()
    assert raw["smtp_enabled"] == "true"
    assert raw["default_page_size"] == "50"

    saved_row = session.exec(
        select(SystemSetting).where(SystemSetting.key == "session_timeout_minutes")
    ).one()
    assert saved_row.value == "120"
    assert saved_row.updated_by == "admin"


@pytest.mark.parametrize(
    "payload",
    [
        {"session_timeout_minutes": "abc"},
        {"session_timeout_minutes": "2"},
        {"session_timeout_minutes": "50000"},
        {"movement_full_edit_window_days": "-1"},
        {"default_page_size": "3"},
        {"smtp_port": "70000"},
        {"smtp_security": "invalid"},
        {"smtp_enabled": True, "smtp_host": "   "},
        {"telegram_enabled": True, "telegram_bot_token": ""},
    ],
)
def test_save_many_validation_errors(session, rx_session, payload):
    with pytest.raises(ServiceError):
        SettingsService.save_many(payload, actor_login="admin")


def test_reset_to_defaults_clears_db_and_cache(session, rx_session):
    SettingsService.save_many(
        {
            "default_page_size": "75",
            "smtp_enabled": True,
            "smtp_host": "smtp.test.local",
        },
        actor_login="admin",
    )
    assert SettingsService.get_int("default_page_size") == 75
    assert SettingsService.get_bool("smtp_enabled") is True

    restart_keys = SettingsService.reset_to_defaults(actor_login="admin")
    assert restart_keys == []
    assert SettingsService.get_int("default_page_size") == 20
    assert SettingsService.get_bool("smtp_enabled") is False
    assert SettingsService.get_str("smtp_host") == ""
    assert session.exec(select(SystemSetting)).all() == []


def test_requires_restart_detection(session, rx_session, monkeypatch):
    patched_specs = tuple(
        replace(spec, requires_restart=True) if spec.key == "default_page_size" else spec
        for spec in SETTINGS_SPECS
    )
    patched_by_key = {spec.key: spec for spec in patched_specs}
    monkeypatch.setattr(setting_service_module, "SETTINGS_SPECS", patched_specs)
    monkeypatch.setattr(setting_service_module, "SETTINGS_BY_KEY", patched_by_key)

    # Збереження дефолтного значення не вимагає перезапуску.
    assert SettingsService.save_many({"default_page_size": "20"}, actor_login="admin") == []
    # Зміна значення повертає ключ у списку requires_restart.
    assert SettingsService.save_many({"default_page_size": "45"}, actor_login="admin") == [
        "default_page_size"
    ]
    # Повторне збереження того ж значення не сигналізує про зміни.
    assert SettingsService.save_many({"default_page_size": "45"}, actor_login="admin") == []
    # Скидання до дефолту зафіксує зміну налаштування з requires_restart=True.
    assert SettingsService.reset_to_defaults(actor_login="admin") == ["default_page_size"]


def test_auth_timeout_applies_without_restart(session, rx_session, monkeypatch):
    fixed_now = datetime(2026, 7, 28, 12, 0, 0)
    monkeypatch.setattr(auth_module, "now_local", lambda: fixed_now)

    service = AuthService()
    assert service._compute_expiry() == fixed_now + timedelta(minutes=60)

    SettingsService.save_many({"session_timeout_minutes": "15"}, actor_login="admin")
    assert service._compute_expiry() == fixed_now + timedelta(minutes=15)


def test_movement_edit_window_applies_without_restart(
    session, rx_session, catalog, places, monkeypatch
):
    fixed_now = datetime(2026, 7, 28, 12, 0, 0)
    monkeypatch.setattr(movement_edit_module, "now_local", lambda: fixed_now)

    cable, _ = catalog
    warehouse, _, _, owner, _ = places
    unit = make_unit(session, cable, warehouse, owner, count=100)
    make_movement(
        session,
        MovementsType.ADMISSION,
        [unit],
        destination_storage=warehouse,
        destination_owner=owner,
        date="2026-07-01",
    )
    movement = make_movement(
        session,
        MovementsType.WRITE_OFF,
        [unit],
        incoming_storage=warehouse,
        incoming_owner=owner,
        date="2026-07-10",  # 18 днів тому відносно 2026-07-28
    )
    unit.is_deleted = True
    session.add(unit)
    session.commit()
    grant(session, "admin", "write_offs:edit_full")

    # За дефолту (30 днів) редагування дозволено.
    verdict = MovementEditService().editability(movement.id, movement.type, "admin")
    assert verdict.allowed is True

    # Зменшуємо вікно до 7 днів — одразу блокує без перезапуску.
    SettingsService.save_many({"movement_full_edit_window_days": "7"}, actor_login="admin")
    verdict = MovementEditService().editability(movement.id, movement.type, "admin")
    assert (verdict.allowed, verdict.reason_code) == (False, "window_expired")
    assert "7 дн." in verdict.message


def test_audit_unit_lines_limit_applies_without_restart(session, rx_session, catalog, places):
    cable, _ = catalog
    warehouse, _, _, owner, _ = places
    units = [make_unit(session, cable, warehouse, owner, count=1) for _ in range(4)]

    SettingsService.save_many({"audit_unit_lines_limit": "3"}, actor_login="admin")
    lines = diff_unit_lines([], snapshot_unit_rows(units), session)
    assert len(lines) == 1
    assert lines[0].kind == "added"
    assert lines[0].title == "Одиниці ТМЦ"
    assert lines[0].new == "4 шт."

    SettingsService.save_many({"audit_unit_lines_limit": "10"}, actor_login="admin")
    lines_detailed = diff_unit_lines([], snapshot_unit_rows(units), session)
    assert len(lines_detailed) == 4
