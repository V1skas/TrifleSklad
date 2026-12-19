"""TS-85: тести inline-створення довідників через LookupCreatorsMixin
(TrifleSklad/movement/inline_creators.py) — перевірка сервісного шару, аудиту
та коректної обробки ServiceError при дублікатах."""

import asyncio

import reflex as rx
from sqlmodel import select

from TrifleSklad import models
from TrifleSklad.actions import Action
from TrifleSklad.audit.engine import get_audit_history
from TrifleSklad.declared import StorageType
from TrifleSklad.movement.inline_creators import LookupCreatorsMixin
from TrifleSklad.states.app import AppState
from tests.conftest import grant


class _HostState(LookupCreatorsMixin, AppState):
    created_log: list[tuple[str, int]] = []

    def _after_create_supplier(self, new_id: int):
        self.created_log.append(("supplier", new_id))

    def _after_create_owner(self, new_id: int):
        self.created_log.append(("owner", new_id))

    def _after_create_payment_type(self, new_id: int):
        self.created_log.append(("payment_type", new_id))

    def _after_create_nds_rate(self, new_id: int):
        self.created_log.append(("nds_rate", new_id))

    def _after_create_worker(self, new_id: int):
        self.created_log.append(("worker", new_id))

    def _after_create_storage(self, new_id: int):
        self.created_log.append(("storage", new_id))


def _make_host_state(user: models.User, perms: list[str]):
    root = rx.State(_reflex_internal_init=True)
    app_state = root.get_substate(AppState.get_full_name().split("."))
    app_state.auth_token = "test-token"
    app_state.user = user
    app_state.user_actions = perms
    host = root.get_substate(_HostState.get_full_name().split("."))
    return host


def test_inline_creators_create_audit_and_reject_duplicates(rx_session, session):
    all_perms = [
        Action.SUPPLIERS_CREATE.value,
        Action.OWNERS_CREATE.value,
        Action.PAYMENT_TYPE_CREATE.value,
        Action.NDS_RATES_CREATE.value,
        Action.WORKERS_CREATE.value,
        Action.STORAGE_CREATE.value,
    ]
    grant(session, "admin", *all_perms)
    user = session.get(models.User, "admin")
    host = _make_host_state(user, all_perms)

    async def run():
        # Supplier
        host.open_supplier_create()
        host.sup_title = "ТОВ Альфа"
        host.sup_edrpou = "12345678"
        res = await host.create_supplier()
        assert host.supplier_create_open is False
        assert res is not None

        # Duplicate supplier -> ServiceError toast, dialog stays open
        host.open_supplier_create()
        host.sup_title = "ТОВ Альфа"
        await host.create_supplier()
        assert host.supplier_create_open is True

        # Owner
        host.open_owner_create()
        host.owner_title = "Власник Тест"
        await host.create_owner()
        assert host.owner_create_open is False

        # PaymentType
        host.open_payment_type_create()
        host.pt_title = "Картка"
        await host.create_payment_type()
        assert host.payment_type_create_open is False

        # NDSRate
        host.open_nds_rate_create()
        host.nds_title = "ПДВ 7%"
        host.nds_rate_value = "7"
        await host.create_nds_rate()
        assert host.nds_rate_create_open is False

        # Worker
        host.open_worker_create()
        host.wrk_fio = "Петренко П."
        await host.create_worker()
        assert host.worker_create_open is False

        # Storage (depends on worker id)
        worker_id = dict(host.created_log)["worker"]
        host.open_storage_create(StorageType.WAREHOUSE, "destination")
        host.st_title = "Склад Тест"
        host.st_id_responsible = str(worker_id)
        await host.create_storage()
        assert host.storage_create_open is False

        # Duplicate storage -> stays open
        host.open_storage_create(StorageType.WAREHOUSE, "destination")
        host.st_title = "Склад Тест"
        host.st_id_responsible = str(worker_id)
        await host.create_storage()
        assert host.storage_create_open is True

    asyncio.run(run())

    created = dict(host.created_log)
    assert set(created.keys()) == {
        "supplier",
        "owner",
        "payment_type",
        "nds_rate",
        "worker",
        "storage",
    }
    assert len(session.exec(select(models.Supplier)).all()) == 1
    assert len(session.exec(select(models.Storage)).all()) == 1

    # Перевіряємо аудит із правильним actor_login
    assert get_audit_history(session, "suppliers", created["supplier"])[0].id_user == "admin"
    assert get_audit_history(session, "owners", created["owner"])[0].id_user == "admin"
    assert get_audit_history(session, "payment_types", created["payment_type"])[0].id_user == "admin"
    assert get_audit_history(session, "nds_rates", created["nds_rate"])[0].id_user == "admin"
    assert get_audit_history(session, "workers", created["worker"])[0].id_user == "admin"
    assert get_audit_history(session, "storage", created["storage"])[0].id_user == "admin"
