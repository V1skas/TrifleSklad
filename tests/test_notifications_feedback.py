"""Тести історії оновлень, модульної доставки сповіщень і зворотного зв'язку (TS-65)."""

import json
import sys
import urllib.request

import pytest

from TrifleSklad.declared.changelog import CHANGELOG, LATEST_VERSION
from TrifleSklad.models import User, Worker
from TrifleSklad.notifications import NotificationDispatcher, NotificationMessage
from TrifleSklad.notifications.channels.telegram import TelegramChannel
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.feedback import FeedbackService
from TrifleSklad.services.setting import SettingsService


@pytest.fixture(autouse=True)
def _clean_runtime():
    SettingsService.invalidate_cache()
    NotificationDispatcher.reset_loaded()
    yield
    SettingsService.invalidate_cache()
    NotificationDispatcher.reset_loaded()


class _FakeHttpResponse:
    def __init__(self, body: dict):
        self._raw = json.dumps(body).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_changelog_structure():
    assert len(CHANGELOG) >= 3
    assert LATEST_VERSION == CHANGELOG[0].version
    assert CHANGELOG[0].version == "0.5.4"
    assert CHANGELOG[0].date == "2026-12-26"
    assert len(CHANGELOG[0].changes) >= 1
    v053 = next((e for e in CHANGELOG if e.version == "0.5.3"), None)
    assert v053 is not None
    assert v053.date == "2026-12-20"
    v052 = next((e for e in CHANGELOG if e.version == "0.5.2"), None)
    assert v052 is not None
    assert v052.date == "2026-12-19"
    v051 = next((e for e in CHANGELOG if e.version == "0.5.1"), None)
    assert v051 is not None
    assert v051.date == "2026-12-17"
    v050 = next((e for e in CHANGELOG if e.version == "0.5.0"), None)
    assert v050 is not None
    assert v050.date == "2026-12-11"
    assert len(v050.groups) == 5
    for entry in CHANGELOG:
        assert entry.version.strip() != ""
        assert entry.date.strip() != ""
        assert len(entry.changes) >= 1 or len(entry.groups) >= 1
        assert all(line.strip() != "" for line in entry.changes)
        for group in entry.groups:
            assert group.title.strip() != ""
            assert len(group.items) >= 1
            assert all(line.strip() != "" for line in group.items)


def test_lazy_loading_does_not_import_disabled_channels(session, rx_session):
    channel_mod = "TrifleSklad.notifications.channels.telegram"
    sys.modules.pop(channel_mod, None)
    NotificationDispatcher.reset_loaded()

    assert NotificationDispatcher.has_enabled_channels() is False
    assert channel_mod not in sys.modules

    with pytest.raises(ServiceError):
        NotificationDispatcher.send(
            NotificationMessage(title="Тест", body="Повідомлення")
        )
    assert channel_mod not in sys.modules


def test_telegram_html_formatting_and_escaping():
    msg = NotificationMessage(
        title="Зворотний зв'язок <v1 & v2>",
        body="Текст <script>alert(1)</script> & деталі",
        metadata={
            "Відправник": "Іванов І.І.",
            "Телефон": "+380501234567",
            "Пошта": "",
        },
    )
    rendered = TelegramChannel.format_html(msg)
    assert "<b>Зворотний зв&#x27;язок &lt;v1 &amp; v2&gt;</b>" in rendered
    assert "<b>Відправник:</b> Іванов І.І." in rendered
    assert "<b>Телефон:</b> +380501234567" in rendered
    assert "Пошта" not in rendered
    assert "Текст &lt;script&gt;alert(1)&lt;/script&gt; &amp; деталі" in rendered


def test_feedback_metadata_includes_only_present_fields():
    full_worker = Worker(
        id=1,
        fio="Петренко П.П.",
        phone_number="+380671112233",
        email="petrenko@example.com",
        position="Комірник",
    )
    full_user = User(login="petrenko", id_worker=1, salt="s", password_hash="h", worker=full_worker)
    meta_full = FeedbackService.build_sender_metadata("petrenko", full_user)
    assert meta_full == {
        "Відправник": "Петренко П.П.",
        "Посада": "Комірник",
        "Телефон": "+380671112233",
        "Пошта": "petrenko@example.com",
    }

    minimal_worker = Worker(
        id=2,
        fio="Сидоренко С.С.",
        phone_number="   ",
        email=None,
        position="",
    )
    minimal_user = User(login="sidorenko", id_worker=2, salt="s", password_hash="h", worker=minimal_worker)
    meta_min = FeedbackService.build_sender_metadata("sidorenko", minimal_user)
    assert meta_min == {"Відправник": "Сидоренко С.С."}


def test_feedback_send_via_telegram_end_to_end(session, rx_session, monkeypatch):
    worker = Worker(
        fio="Коваленко О.М.",
        phone_number="+380991112233",
        email="kovalenko@example.com",
        position="Менеджер складу",
    )
    session.add(worker)
    session.commit()
    session.refresh(worker)

    user = User(login="kovalenko", id_worker=worker.id, salt="s", password_hash="h")
    session.add(user)
    session.commit()

    SettingsService.save_many(
        {
            "telegram_enabled": True,
            "telegram_bot_token": "99999:TEST_TOKEN",
            "telegram_chat_id": "-100777888",
        },
        actor_login="admin",
    )

    captured = {}

    def _fake_urlopen(req, timeout=10):
        captured["url"] = req.full_url
        captured["timeout"] = timeout
        captured["payload"] = json.loads(req.data.decode("utf-8"))
        return _FakeHttpResponse({"ok": True, "result": {"message_id": 42}})

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)

    result = FeedbackService.send_feedback("kovalenko", "Потрібно додати фільтр за датою")

    assert result.ok is True
    assert result.sent_channels == ["telegram"]
    assert captured["url"] == "https://api.telegram.org/bot99999:TEST_TOKEN/sendMessage"
    assert captured["payload"]["chat_id"] == "-100777888"
    assert captured["payload"]["parse_mode"] == "HTML"
    text = captured["payload"]["text"]
    assert "Коваленко О.М." in text
    assert "+380991112233" in text
    assert "kovalenko@example.com" in text
    assert "Менеджер складу" in text
    assert "Потрібно додати фільтр за датою" in text


def test_feedback_validation_and_error_cases(session, rx_session, monkeypatch):
    with pytest.raises(ServiceError):
        FeedbackService.send_feedback("admin", "   ")

    # Канали вимкнені -> ServiceError.
    with pytest.raises(ServiceError):
        FeedbackService.send_feedback("admin", "Тест")

    # Канал увімкнений, але chat_id порожній -> ServiceError.
    SettingsService.save_many(
        {
            "telegram_enabled": True,
            "telegram_bot_token": "99999:TEST_TOKEN",
            "telegram_chat_id": "",
        },
        actor_login="admin",
    )
    with pytest.raises(ServiceError):
        FeedbackService.send_feedback("admin", "Тест")

    # Помилка Telegram API -> ServiceError.
    SettingsService.save_many(
        {
            "telegram_enabled": True,
            "telegram_bot_token": "99999:TEST_TOKEN",
            "telegram_chat_id": "-100777888",
        },
        actor_login="admin",
    )

    def _fake_urlopen_fail(req, timeout=10):
        return _FakeHttpResponse({"ok": False, "description": "Bad Request: chat not found"})

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen_fail)
    with pytest.raises(ServiceError):
        FeedbackService.send_feedback("admin", "Тест")


def test_feedback_http_error_handled(session, rx_session, monkeypatch):
    SettingsService.save_many(
        {
            "telegram_enabled": True,
            "telegram_bot_token": "99999:TEST_TOKEN",
            "telegram_chat_id": "-100777888",
        },
        actor_login="admin",
    )

    def _fake_urlopen_exc(req, timeout=10):
        raise OSError("network unreachable")

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen_exc)
    with pytest.raises(ServiceError):
        FeedbackService.send_feedback("admin", "Тест")
