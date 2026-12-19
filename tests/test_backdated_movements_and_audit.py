"""TS-55: Тести на коректне сортування рухів при внесенні документів заднім числом
та підтримку кастомної сводки автоперенесення в AuditLog.
"""

from TrifleSklad import models
from TrifleSklad.audit import record_action
from TrifleSklad.audit.actions.movement import AdmissionCreated
from TrifleSklad.audit.base import FieldChange
from TrifleSklad.dao.product_catalog import ProductCatalogDao
from TrifleSklad.dao.storage import StorageDao
from TrifleSklad.dao.supplier import SupplierDao
from TrifleSklad.services.movement import MovementService
from TrifleSklad.services.receipt import AdmissionService
from TrifleSklad.declared import MovementsStatus, MovementsType, StorageType
from TrifleSklad.movement.list_mixin import MovementListFilterMixin
from TrifleSklad.services.audit import AuditService
from TrifleSklad.services.reports.catalog_movements import CatalogMovementsReportService
from tests.conftest import make_movement, make_unit


def test_backdated_movements_do_not_shadow_newer_dates(rx_session, session, catalog, places):
    _, device = catalog
    warehouse, _, _, owner, _ = places

    client = models.Storage(title="Клієнт ТОВ", type=StorageType.CLIENT)
    worker = models.Worker(fio="Монтажник Іван", position="Монтажник")
    supplier = models.Supplier(title="Постачальник Альфа")
    payment_type = models.PaymentType(title="Безготівковий")
    session.add_all([client, worker, supplier, payment_type])
    session.commit()

    u_new = make_unit(session, device, client, owner, serial="SN-NEW-2026")
    u_old = make_unit(session, device, client, owner, serial="SN-OLD-2018")
    u_shared = make_unit(session, device, client, owner, serial="SN-SHARED")

    # 1. Спочатку створюємо свіжі рухи за 2026 рік (менший Movement.id)
    adm_2026 = make_movement(
        session,
        MovementsType.ADMISSION,
        [u_new],
        destination_storage=warehouse,
        destination_owner=owner,
        date="2026-11-15",
        status=MovementsStatus.CLOSED,
        price=1500.0,
    )
    session.add(
        models.Admission(
            id=adm_2026.id,
            id_payment_type=payment_type.id,
            id_supplier=supplier.id,
            flag_nds=False,
        )
    )
    ci_2026 = make_movement(
        session,
        MovementsType.CLIENT_ISSUE,
        [u_new, u_shared],
        incoming_storage=warehouse,
        incoming_owner=owner,
        destination_storage=client,
        destination_owner=owner,
        date="2026-11-20",
        status=MovementsStatus.CLOSED,
    )
    session.add(
        models.ClientIssue(
            id=ci_2026.id,
            id_recipient=worker.id,
            contract_number="ДОГ-2026/999",
            installation_address="вул. Нова, 10",
        )
    )
    session.commit()

    # 2. Потім вставляємо старі рухи за 2018 рік (БІЛЬШИЙ Movement.id!)
    adm_2018 = make_movement(
        session,
        MovementsType.ADMISSION,
        [u_old, u_shared],
        destination_storage=warehouse,
        destination_owner=owner,
        date="2018-05-10",
        status=MovementsStatus.CLOSED,
        price=800.0,
    )
    session.add(
        models.Admission(
            id=adm_2018.id,
            id_payment_type=payment_type.id,
            id_supplier=supplier.id,
            flag_nds=False,
        )
    )
    ci_2018 = make_movement(
        session,
        MovementsType.CLIENT_ISSUE,
        [u_old, u_shared],
        incoming_storage=warehouse,
        incoming_owner=owner,
        destination_storage=client,
        destination_owner=owner,
        date="2018-05-12",
        status=MovementsStatus.CLOSED,
    )
    session.add(
        models.ClientIssue(
            id=ci_2018.id,
            id_recipient=worker.id,
            contract_number="АРХИВ-2018/01",
            installation_address="вул. Стара, 1",
        )
    )
    session.commit()

    assert ci_2018.id > ci_2026.id
    assert adm_2018.id > adm_2026.id

    # Перевірка 1: останній договір клієнта — саме за 2026-11-20, а не перетертий 2018 роком
    contracts = StorageDao.get_latest_contracts_for_clients(session, [client.id])
    assert contracts[client.id] == ("ДОГ-2026/999", "вул. Нова, 10")

    # Перевірка 2: остання видача конкретної одиниці (u_shared має і 2018, і 2026)
    latest_by_product = StorageDao.get_latest_client_issue_by_products(
        session, client.id, [u_shared.id, u_old.id]
    )
    assert latest_by_product[u_shared.id][:3] == (ci_2026.id, "2026-11-20", "ДОГ-2026/999")
    assert latest_by_product[u_old.id][:3] == (ci_2018.id, "2018-05-12", "АРХИВ-2018/01")

    # Перевірка 3: останні рухи по місцю зберігання (2026 перед 2018)
    client_movements = StorageDao.get_storage_movements(session, client.id, limit=10)
    assert [m.id for m in client_movements] == [ci_2026.id, ci_2018.id]

    # Перевірка 4: останні рухи в картці каталогу (спочатку 2026)
    recent_catalog = ProductCatalogDao.get_recent_movements(session, device.id, limit=10)
    assert [m.id for m, _ in recent_catalog] == [
        ci_2026.id,
        adm_2026.id,
        ci_2018.id,
        adm_2018.id,
    ]

    # Перевірка 5: постачання постачальника (2026 перед 2018)
    supplier_admissions = SupplierDao.get_supplier_admissions(session, supplier.id, limit=10)
    assert [a.id for a in supplier_admissions] == [adm_2026.id, adm_2018.id]

    # Перевірка 6: модалка рухів по каталогу (2026 перед 2018)
    _, catalog_lines = CatalogMovementsReportService().get_movements_by_catalog(device.id, page=1, limit=20)
    assert [line.movement.id for line in catalog_lines] == [
        ci_2026.id,
        adm_2026.id,
        ci_2018.id,
        adm_2018.id,
    ]

    # Перевірка 7: історія однієї одиниці (u_shared: 2018-05-10 -> 2018-05-12 -> 2026-11-20)
    history = MovementService().get_history_by_product_id(u_shared.id)
    assert [m.id for m in history] == [adm_2018.id, ci_2018.id, ci_2026.id]

    # Перевірка 8: дефолтне сортування журналів (date DESC, id DESC) ставить 2026 першим
    assert MovementListFilterMixin.DEFAULT_SORT_SPECS == [("date", "desc")]
    _, admissions = AdmissionService().get_paginated(
        page=1, limit=20, sort_specs=MovementListFilterMixin.DEFAULT_SORT_SPECS
    )
    assert [a.id for a in admissions] == [adm_2026.id, adm_2018.id]

    _, client_issues = MovementService().get_by_type_paginated(
        MovementsType.CLIENT_ISSUE,
        page=1,
        limit=20,
        sort_specs=MovementListFilterMixin.DEFAULT_SORT_SPECS,
    )
    assert [m.id for m in client_issues] == [ci_2026.id, ci_2018.id]


def test_audit_action_preserves_custom_summary(rx_session, session):
    custom_summary = "Створено автоматично під час перенесення бекапу старого складу"
    action = AdmissionCreated(summary=custom_summary)
    action.fields["date"] = FieldChange(old=None, new="2018-05-10")
    record_action(session, "admin", 42, action)
    session.commit()

    rows = AuditService().history_for("admissions", 42)
    assert len(rows) == 1
    assert rows[0][4] == custom_summary
    # Без кастомного summary поведінка лишається стандартною
    assert AdmissionCreated().summary_text() == "Створено"
