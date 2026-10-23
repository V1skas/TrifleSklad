import pytest
from sqlmodel import Session

from TrifleSklad import models
from TrifleSklad.audit import get_audit_history, parse_changes
from TrifleSklad.audit.actions.user import UserUpdated
from TrifleSklad.audit.actions.worker import WorkerUpdated
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.user import UserService, generate_password_hash, generate_salt


@pytest.fixture
def test_user(session: Session):
    worker = models.Worker(
        id=1,
        fio="Шевченко Тарас",
        phone_number="+380501112233",
        position="Інженер",
        email="shevchenko@example.com",
    )
    salt = generate_salt()
    pw_hash = generate_password_hash("Secret123", salt)
    user = models.User(
        login="taras",
        id_worker=worker.id,
        salt=salt,
        password_hash=pw_hash,
    )
    session.add(worker)
    session.add(user)
    session.commit()
    return user, worker


def test_update_profile_fio_and_phone(rx_session, session, test_user):
    user, worker = test_user
    service = UserService()

    updated = service.update_profile(
        login=user.login,
        fio="Шевченко Тарас Григорович",
        phone_number="+380509998877",
    )

    assert updated.worker.fio == "Шевченко Тарас Григорович"
    assert updated.worker.phone_number == "+380509998877"

    # Перевірка запису в БД
    db_worker = session.get(models.Worker, worker.id)
    assert db_worker.fio == "Шевченко Тарас Григорович"
    assert db_worker.phone_number == "+380509998877"

    # Перевірка аудиту
    history = get_audit_history(session, "workers", worker.id)
    assert len(history) == 1
    action = parse_changes(history[0])
    assert isinstance(action, WorkerUpdated)
    assert action.fields["fio"].old == "Шевченко Тарас"
    assert action.fields["fio"].new == "Шевченко Тарас Григорович"
    assert action.fields["phone_number"].old == "+380501112233"
    assert action.fields["phone_number"].new == "+380509998877"


def test_update_profile_duplicate_fio_raises(rx_session, session, test_user):
    user, worker = test_user
    other_worker = models.Worker(
        id=2,
        fio="Франко Іван",
        position="Менеджер",
    )
    session.add(other_worker)
    session.commit()

    service = UserService()
    with pytest.raises(ServiceError, match="Співробітник з таким ПІБ вже існує!"):
        service.update_profile(
            login=user.login,
            fio="Франко Іван",
            phone_number=worker.phone_number,
        )


def test_update_profile_empty_fio_raises(rx_session, session, test_user):
    user, worker = test_user
    service = UserService()
    with pytest.raises(ServiceError, match="Вкажіть ПІБ співробітника!"):
        service.update_profile(
            login=user.login,
            fio="   ",
            phone_number=worker.phone_number,
        )


def test_update_profile_password_success(rx_session, session, test_user):
    user, worker = test_user
    service = UserService()

    service.update_profile(
        login=user.login,
        fio=worker.fio,
        phone_number=worker.phone_number,
        current_password="Secret123",
        new_password="NewSecurePassword456",
    )

    session.expire_all()
    db_user = session.get(models.User, user.login)
    assert generate_password_hash("NewSecurePassword456", db_user.salt) == db_user.password_hash

    # Аудит UserUpdated
    history = get_audit_history(session, "users", user.login)
    assert len(history) == 1
    action = parse_changes(history[0])
    assert isinstance(action, UserUpdated)
    assert action.fields["password"].new == "Змінено"

    # Оскільки ФІО й телефон не змінювались, аудит workers не створюється
    worker_history = get_audit_history(session, "workers", worker.id)
    assert len(worker_history) == 0


def test_update_profile_wrong_current_password_raises(rx_session, session, test_user):
    user, worker = test_user
    service = UserService()

    with pytest.raises(ServiceError, match="Поточний пароль вказано невірно!"):
        service.update_profile(
            login=user.login,
            fio="Шевченко Тарас Оновлений",
            phone_number=worker.phone_number,
            current_password="WrongPassword",
            new_password="ValidNewPassword123",
        )

    # Перевірка атомарності відкату: ФІО не змінилось
    session.expire_all()
    db_worker = session.get(models.Worker, worker.id)
    assert db_worker.fio == "Шевченко Тарас"


def test_update_profile_invalid_password_chars_raises(rx_session, session, test_user):
    user, worker = test_user
    service = UserService()

    with pytest.raises(ServiceError, match="Пароль містить недопустимі символи!"):
        service.update_profile(
            login=user.login,
            fio=worker.fio,
            phone_number=worker.phone_number,
            current_password="Secret123",
            new_password="ПарольКирилицею",
        )
