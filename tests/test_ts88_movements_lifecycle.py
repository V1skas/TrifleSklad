"""TS-88: комплексні тести життєвого циклу всіх 9 операцій руху ТМЦ.

Перевіряє створення, перегляд (eager-load поза сесією без DetachedInstanceError),
редагування, скасування (через movement_posting.apply / revert), серійні номери,
позначки `excluded_from_accounting`, закриття/відкат заявок, аудит-лог і
атомарність транзакцій при ServiceError.
"""

import pytest
from sqlmodel import select

from TrifleSklad import models
from TrifleSklad.audit.engine import get_audit_history
from TrifleSklad.declared import (
    MovementsStatus,
    MovementsType,
    RequestStatus,
    StorageType,
    sale_line_cost,
)
from TrifleSklad.services.client_issue import ClientIssueService
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.issue import IssueService
from TrifleSklad.services.movement import MovementService
from TrifleSklad.services.receipt import AdmissionService, PostingService
from TrifleSklad.services.sale import SaleService
from TrifleSklad.services.sale_return import SaleReturnService
from tests.conftest import make_unit


def _make_admission_deps(session):
    supplier = models.Supplier(title="Постачальник 1")
    payment_type = models.PaymentType(title="Безготівковий")
    nds_rate = models.NDSRate(title="ПДВ 20%", rate=20.0)
    worker = models.Worker(fio="Іванов Іван")
    session.add_all([supplier, payment_type, nds_rate, worker])
    session.commit()
    return supplier, payment_type, nds_rate, worker


def test_admission_lifecycle_with_duplicate_catalog_and_eager_load(
    rx_session, session, catalog, places
):
    cable, device = catalog
    warehouse, _, _, owner, _ = places
    supplier, payment_type, nds_rate, _ = _make_admission_deps(session)

    no_fixed = models.ProductCatalog(
        title="Пісок",
        unit="парт",
        capacity_unit="кг",
        divisible=True,
        uniq=False,
        capacity=0,
        no_fixed_capacity=True,
    )
    session.add(no_fixed)
    session.commit()

    # Два окремих detached-екземпляри ProductCatalog з одним PK (імітує діалог додавання)
    cat_nf_1 = session.get(models.ProductCatalog, no_fixed.id)
    session.expunge(cat_nf_1)
    cat_nf_2 = session.get(models.ProductCatalog, no_fixed.id)
    session.expunge(cat_nf_2)

    u_cable = models.Product(
        id_product_catalog=cable.id,
        id_storage=warehouse.id,
        id_owner=owner.id,
        count=100,
    )
    u_dev = models.Product(
        id_product_catalog=device.id,
        id_storage=warehouse.id,
        id_owner=owner.id,
        serial_number="ADM-SN-1",
        count=1,
    )
    u_nf1 = models.Product(
        id_product_catalog=no_fixed.id,
        id_storage=warehouse.id,
        id_owner=owner.id,
        count=12.5,
    )
    u_nf2 = models.Product(
        id_product_catalog=no_fixed.id,
        id_storage=warehouse.id,
        id_owner=owner.id,
        count=7.5,
    )

    admission = models.Admission(
        id_supplier=supplier.id,
        id_payment_type=payment_type.id,
        id_nds_rate=nds_rate.id,
        flag_nds=True,
        invoice_number="INV-88-001",
        movement=models.Movement(
            type=MovementsType.ADMISSION,
            id_user="admin",
            id_destination_storage=warehouse.id,
            id_destination_owner=owner.id,
            date="2026-08-01",
            comment="Тест",
            status=MovementsStatus.CREATED,
            total_cost=1500.0,
            products_catalog=[
                models.MovementProductsCatalog(
                    id_product_catalog=cable.id, count=1, price=500.0, products=[u_cable]
                ),
                models.MovementProductsCatalog(
                    id_product_catalog=device.id, count=1, price=800.0, products=[u_dev]
                ),
                models.MovementProductsCatalog(
                    id_product_catalog=no_fixed.id,
                    count=1,
                    price=100.0,
                    product=cat_nf_1,
                    products=[u_nf1],
                ),
                models.MovementProductsCatalog(
                    id_product_catalog=no_fixed.id,
                    count=1,
                    price=100.0,
                    product=cat_nf_2,
                    products=[u_nf2],
                ),
            ],
        ),
    )

    svc = AdmissionService()
    created = svc.add_one(admission, "admin")
    assert created.id is not None

    # Перевіряємо eager-load поза сесією (без DetachedInstanceError)
    loaded = svc.get_by_id_with_all_relationship(created.id)
    assert loaded is not None
    assert loaded.nds_rate.rate == 20.0
    assert loaded.supplier.title == "Постачальник 1"
    assert loaded.payment_type.title == "Безготівковий"
    assert len(loaded.movement.products_catalog) == 4
    total_units = sum(len(pc.products) for pc in loaded.movement.products_catalog)
    assert total_units == 4

    # Регресія: холодний кеш SettingsService не має відкочувати транзакцію edit_one
    from TrifleSklad.services.setting import SettingsService

    SettingsService.invalidate_cache()

    # Редагування: видаляємо останню позицію через removed_line_ids -> фізичне видалення одиниці
    removed_line = loaded.movement.products_catalog[-1]
    removed_unit_id = removed_line.products[0].id
    loaded.movement.comment = "Оновлено"
    loaded.movement.products_catalog = loaded.movement.products_catalog[:-1]
    edited = svc.edit_one(
        loaded, "admin", reason="Виправлення", removed_line_ids=[removed_line.id]
    )
    assert edited.movement.comment == "Оновлено"
    assert session.get(models.Product, removed_unit_id) is None

    # Якщо одиниця використовується в іншому русі — видалення позиції та всього документа заблоковано
    reloaded = svc.get_by_id_with_all_relationship(created.id)
    dev_line = next(
        pc for pc in reloaded.movement.products_catalog if pc.id_product_catalog == device.id
    )
    dev_unit = session.get(models.Product, dev_line.products[0].id)
    wo = MovementService().add_one(
        {
            "type": MovementsType.WRITE_OFF,
            "id_user": "admin",
            "id_incoming_storage": warehouse.id,
            "id_incoming_owner": owner.id,
            "date": "2026-08-02",
            "comment": "wo",
            "status": MovementsStatus.CREATED,
            "movement_products_list": [dev_unit],
        },
        "admin",
    )

    with pytest.raises(ServiceError):
        svc.edit_one(reloaded, "admin", removed_line_ids=[dev_line.id])
    with pytest.raises(ServiceError):
        svc.delete_one(created.id, "admin")

    # Після скасування списання позиції досі мають посилання (історія) — delete_one має відмовити
    # Перевіряємо повний delete_one на свіжому оприбуткуванні
    posting = models.Posting(
        invoice_number="POST-88-001",
        movement=models.Movement(
            type=MovementsType.POSTING,
            id_user="admin",
            id_destination_storage=warehouse.id,
            id_destination_owner=owner.id,
            date="2026-08-03",
            comment="posting",
            status=MovementsStatus.CREATED,
            total_cost=0.0,
            products_catalog=[
                models.MovementProductsCatalog(
                    id_product_catalog=device.id,
                    count=1,
                    price=0.0,
                    products=[
                        models.Product(
                            id_product_catalog=device.id,
                            id_storage=warehouse.id,
                            id_owner=owner.id,
                            serial_number="POST-SN-1",
                            count=1,
                        )
                    ],
                )
            ],
        ),
    )
    psvc = PostingService()
    created_post = psvc.add_one(posting, "admin")
    loaded_post = psvc.get_by_id_with_all_relationship(created_post.id)
    post_unit_id = loaded_post.movement.products_catalog[0].products[0].id
    psvc.delete_one(created_post.id, "admin", reason="Помилка")
    assert session.get(models.Posting, created_post.id) is None
    assert session.get(models.Product, post_unit_id) is None

    # Перевіряємо, що аудит зафіксував create/update/delete
    adm_audit = get_audit_history(session, "admissions", created.id)
    assert [a.action for a in adm_audit] == ["update", "create"]
    post_audit = get_audit_history(session, "postings", created_post.id)
    assert [a.action for a in post_audit] == ["delete", "create"]
    assert wo.id is not None


def test_movement_write_off_transfer_and_return_lifecycle(
    rx_session, session, catalog, places
):
    cable, device = catalog
    warehouse, warehouse2, site, owner, owner2 = places
    msvc = MovementService()

    # 1. WRITE_OFF: add_one -> is_deleted=True -> cancel_movement -> restore
    u_wo = make_unit(session, cable, warehouse, owner, count=100)
    wo = msvc.add_one(
        {
            "type": MovementsType.WRITE_OFF,
            "id_user": "admin",
            "id_incoming_storage": warehouse.id,
            "id_incoming_owner": owner.id,
            "date": "2026-08-01",
            "comment": "Брак",
            "status": MovementsStatus.CREATED,
            "movement_products_list": [u_wo],
        },
        "admin",
    )
    session.expire_all()
    assert session.get(models.Product, u_wo.id).is_deleted is True

    msvc.cancel_movement(wo.id, "admin", reason="Помилкове списання")
    session.expire_all()
    assert session.get(models.Product, u_wo.id).is_deleted is False
    assert session.get(models.Movement, wo.id).status == MovementsStatus.CANCELED
    wo_logs = get_audit_history(session, "write_offs", wo.id)
    assert wo_logs[0].action == "update"
    assert "Помилкове списання" in wo_logs[0].changes

    # 2. MOVEMENT: relocate + serials -> edit_one -> cancel_movement -> revert to source
    u_tr = make_unit(session, device, warehouse, owner, serial="OLD-SN")
    tr = msvc.add_one(
        {
            "type": MovementsType.MOVEMENT,
            "id_user": "admin",
            "id_incoming_storage": warehouse.id,
            "id_incoming_owner": owner.id,
            "id_destination_storage": warehouse2.id,
            "id_destination_owner": owner2.id,
            "date": "2026-08-02",
            "comment": "Переміщення",
            "status": MovementsStatus.CREATED,
            "movement_products_list": [u_tr],
        },
        "admin",
        serials={u_tr.id: "NEW-SN"},
    )
    session.expire_all()
    u_tr_db = session.get(models.Product, u_tr.id)
    assert (u_tr_db.id_storage, u_tr_db.id_owner) == (warehouse2.id, owner2.id)
    assert u_tr_db.serial_number == "NEW-SN"

    msvc.edit_one({"id": tr.id, "comment": "Переміщення (оновлено)"}, "admin")
    session.expire_all()
    assert session.get(models.Movement, tr.id).comment == "Переміщення (оновлено)"

    msvc.cancel_movement(tr.id, "admin", reason="Відміна")
    session.expire_all()
    u_tr_db = session.get(models.Product, u_tr.id)
    assert (u_tr_db.id_storage, u_tr_db.id_owner) == (warehouse.id, owner.id)

    # 3. RETURN: змінює лише склад (власники зберігаються!) + excluded_flags -> cancel
    u_ret1 = make_unit(session, device, site, owner, serial="RET-1")
    u_ret2 = make_unit(session, device, site, owner2, serial="RET-2")
    ret = msvc.add_one(
        {
            "type": MovementsType.RETURN,
            "id_user": "admin",
            "id_incoming_storage": site.id,
            "id_destination_storage": warehouse.id,
            "date": "2026-08-03",
            "comment": "Повернення",
            "status": MovementsStatus.CREATED,
            "movement_products_list": [u_ret1, u_ret2],
        },
        "admin",
        excluded_flags={u_ret1.id: True, u_ret2.id: False},
    )
    session.expire_all()
    r1 = session.get(models.Product, u_ret1.id)
    r2 = session.get(models.Product, u_ret2.id)
    assert (r1.id_storage, r1.id_owner, r1.excluded_from_accounting) == (
        warehouse.id, owner.id, True
    )
    assert (r2.id_storage, r2.id_owner, r2.excluded_from_accounting) == (
        warehouse.id, owner2.id, False
    )

    msvc.cancel_movement(ret.id, "admin", reason="Відміна повернення")
    session.expire_all()
    r1 = session.get(models.Product, u_ret1.id)
    r2 = session.get(models.Product, u_ret2.id)
    assert (r1.id_storage, r1.id_owner) == (site.id, owner.id)
    assert (r2.id_storage, r2.id_owner) == (site.id, owner2.id)


def test_issue_and_client_issue_lifecycle_with_request_revert(
    rx_session, session, catalog, places
):
    cable, device = catalog
    warehouse, _, site, owner, _ = places
    _, _, _, worker = _make_admission_deps(session)
    client_st = models.Storage(title="Клієнт 1", type=StorageType.CLIENT)
    session.add(client_st)
    session.commit()

    u_exp = make_unit(session, cable, warehouse, owner, count=100)
    u_uniq = make_unit(session, device, warehouse, owner, serial="ISS-OLD")

    req = models.Request(
        type=MovementsType.ISSUE,
        id_author="admin",
        id_responsible=worker.id,
        id_destination_storage=site.id,
        date="2026-08-03",
        status=RequestStatus.NEW,
        comment="Заявка на видачу",
    )
    session.add(req)
    session.commit()

    issue = models.Issue(
        id_recipient=worker.id,
        movement=models.Movement(
            type=MovementsType.ISSUE,
            id_user="admin",
            id_incoming_storage=warehouse.id,
            id_incoming_owner=owner.id,
            id_destination_storage=site.id,
            id_destination_owner=owner.id,
            date="2026-08-04",
            comment="Видача",
            status=MovementsStatus.CREATED,
            products_catalog=[
                models.MovementProductsCatalog(
                    id_product_catalog=cable.id, count=1, products=[u_exp]
                ),
                models.MovementProductsCatalog(
                    id_product_catalog=device.id, count=1, products=[u_uniq]
                ),
            ],
        ),
    )

    isvc = IssueService()
    created_iss = isvc.add_one(
        issue, "admin", serials={u_uniq.id: "ISS-NEW"}, request_id=req.id
    )
    session.expire_all()
    u_exp_db = session.get(models.Product, u_exp.id)
    assert u_exp_db.is_deleted is False
    assert u_exp_db.id_storage == site.id
    u_uniq_db = session.get(models.Product, u_uniq.id)
    assert u_uniq_db.is_deleted is False
    assert u_uniq_db.id_storage == site.id
    assert u_uniq_db.serial_number == "ISS-NEW"
    req_db = session.get(models.Request, req.id)
    assert req_db.status == RequestStatus.COMPLETED
    assert req_db.id_movement == created_iss.id

    loaded = isvc.get_by_id_with_all_relationship(created_iss.id)
    assert loaded.recipient.fio == "Іванов Іван"
    loaded.movement.comment = "Видача оновлена"
    isvc.edit_one(loaded, "admin")
    session.expire_all()
    assert session.get(models.Movement, created_iss.id).comment == "Видача оновлена"

    MovementService().cancel_movement(
        created_iss.id, "admin", reason="Відміна", revert_stock=True, revert_request=True
    )
    session.expire_all()
    u_exp_db = session.get(models.Product, u_exp.id)
    assert u_exp_db.is_deleted is False
    assert u_exp_db.id_storage == warehouse.id
    assert session.get(models.Product, u_uniq.id).id_storage == warehouse.id
    req_db = session.get(models.Request, req.id)
    assert req_db.status == RequestStatus.NEW
    assert req_db.id_movement is None

    # ClientIssueService: і витратний, і унікальний переїжджають до клієнта без списання
    c_exp = make_unit(session, cable, warehouse, owner, count=50)
    c_uniq = make_unit(session, device, warehouse, owner, serial="CLI-1")
    cli = models.ClientIssue(
        id_recipient=worker.id,
        installation_address="вул. Тестова, 1",
        movement=models.Movement(
            type=MovementsType.CLIENT_ISSUE,
            id_user="admin",
            id_incoming_storage=warehouse.id,
            id_incoming_owner=owner.id,
            id_destination_storage=client_st.id,
            id_destination_owner=owner.id,
            date="2026-08-05",
            comment="Клієнту",
            status=MovementsStatus.CREATED,
            products_catalog=[
                models.MovementProductsCatalog(
                    id_product_catalog=cable.id, count=1, products=[c_exp]
                ),
                models.MovementProductsCatalog(
                    id_product_catalog=device.id, count=1, products=[c_uniq]
                ),
            ],
        ),
    )
    csvc = ClientIssueService()
    created_cli = csvc.add_one(cli, "admin", serials={c_uniq.id: "CLI-1-NEW"})
    session.expire_all()
    c_exp_db = session.get(models.Product, c_exp.id)
    assert c_exp_db.is_deleted is False
    assert c_exp_db.id_storage == client_st.id
    c_uniq_db = session.get(models.Product, c_uniq.id)
    assert c_uniq_db.id_storage == client_st.id
    assert c_uniq_db.serial_number == "CLI-1-NEW"

    loaded_cli = csvc.get_by_id_with_all_relationship(created_cli.id)
    loaded_cli.installation_address = "вул. Нова, 2"
    csvc.edit_one(loaded_cli, "admin")
    session.expire_all()
    assert (
        session.get(models.ClientIssue, created_cli.id).installation_address
        == "вул. Нова, 2"
    )

    MovementService().cancel_movement(created_cli.id, "admin", reason="Відміна клієнту")
    session.expire_all()
    c_exp_db = session.get(models.Product, c_exp.id)
    assert c_exp_db.is_deleted is False
    assert c_exp_db.id_storage == warehouse.id
    assert session.get(models.Product, c_uniq.id).id_storage == warehouse.id


def test_sale_and_sale_return_lifecycle(rx_session, session, catalog, places):
    cable, device = catalog
    warehouse, warehouse2, _, owner, _ = places
    _, _, _, worker = _make_admission_deps(session)

    # Часткова бухта (25 з 100) + унікальний роутер
    u_cable = make_unit(session, cable, warehouse, owner, count=25)
    u_dev = make_unit(session, device, warehouse, owner, serial="SALE-OLD")

    req = models.Request(
        type=MovementsType.SALE,
        id_author="admin",
        id_responsible=worker.id,
        date="2026-08-05",
        status=RequestStatus.NEW,
        comment="Заявка на продаж",
    )
    session.add(req)
    session.commit()

    ssvc = SaleService()
    sale = ssvc.add_one(
        {
            "id_user": "admin",
            "id_incoming_storage": warehouse.id,
            "id_incoming_owner": owner.id,
            "id_responsible": worker.id,
            "client_info": "ТОВ Тест",
            "date": "2026-08-06",
            "comment": "Продаж",
            "status": MovementsStatus.CREATED,
            "movement_products_list": [u_cable, u_dev],
            "prices": {cable.id: 1000.0, device.id: 500.0},
        },
        "admin",
        serials={u_dev.id: "SALE-NEW"},
        request_id=req.id,
    )
    expected_total = sale_line_cost(1000.0, [(25, True, 100)]) + sale_line_cost(
        500.0, [(1, False, 0)]
    )
    assert expected_total == 750.0
    session.expire_all()
    assert session.get(models.Movement, sale.id).total_cost == expected_total
    assert session.get(models.Product, u_cable.id).is_deleted is True
    assert session.get(models.Product, u_dev.id).is_deleted is True
    assert session.get(models.Product, u_dev.id).serial_number == "SALE-NEW"
    assert session.get(models.Request, req.id).status == RequestStatus.COMPLETED

    ssvc.edit_one({"id": sale.id, "client_info": "ТОВ Оновлено"}, "admin")
    session.expire_all()
    assert session.get(models.Sale, sale.id).client_info == "ТОВ Оновлено"

    # Повернення продажу: бере продані одиниці, відновлює й переносить на warehouse2
    srsvc = SaleReturnService()
    sale_units = srsvc.get_sale_units(sale.id)
    assert {u.id for u in sale_units} == {u_cable.id, u_dev.id}

    sr = srsvc.add_one(
        {
            "id_sale": sale.id,
            "id_user": "admin",
            "id_destination_storage": warehouse2.id,
            "date": "2026-08-07",
            "comment": "Повернення",
            "status": MovementsStatus.CREATED,
            "product_ids": [u_dev.id],
            "compensations": {device.id: 450.0},
        },
        "admin",
        excluded_flags={u_dev.id: True},
    )
    session.expire_all()
    u_dev_db = session.get(models.Product, u_dev.id)
    assert u_dev_db.is_deleted is False
    assert (u_dev_db.id_storage, u_dev_db.id_owner) == (warehouse2.id, owner.id)
    assert u_dev_db.excluded_from_accounting is True
    assert session.get(models.Movement, sr.id).total_cost == 450.0

    # get_sale_units_for_edit повертає і ще продану бухту, і повернутий роутер
    edit_units = srsvc.get_sale_units_for_edit(sale.id, sr.id)
    assert {u.id for u in edit_units} == {u_cable.id, u_dev.id}

    srsvc.edit_one({"id": sr.id, "comment": "Повернення оновлено"}, "admin")
    session.expire_all()
    assert session.get(models.Movement, sr.id).comment == "Повернення оновлено"

    # Скасування повернення продажу -> роутер знову is_deleted=True
    MovementService().cancel_movement(sr.id, "admin", reason="Відміна повернення")
    session.expire_all()
    assert session.get(models.Product, u_dev.id).is_deleted is True

    # Скасування продажу -> обидві одиниці знову активні, заявка повертається в NEW
    MovementService().cancel_movement(
        sale.id, "admin", reason="Відміна продажу", revert_stock=True, revert_request=True
    )
    session.expire_all()
    assert session.get(models.Product, u_cable.id).is_deleted is False
    assert session.get(models.Product, u_dev.id).is_deleted is False
    assert session.get(models.Request, req.id).status == RequestStatus.NEW


def test_transaction_atomicity_on_service_error(rx_session, session, catalog, places):
    _, device = catalog
    warehouse, _, _, owner, _ = places
    _, _, _, _ = _make_admission_deps(session)

    # Дублікат invoice_number не має залишати зайві Movement / Product
    u1 = models.Product(
        id_product_catalog=device.id,
        id_storage=warehouse.id,
        id_owner=owner.id,
        serial_number="ATOM-1",
        count=1,
    )
    p1 = models.Posting(
        invoice_number="DUP-88",
        movement=models.Movement(
            type=MovementsType.POSTING,
            id_user="admin",
            id_destination_storage=warehouse.id,
            id_destination_owner=owner.id,
            date="2026-08-01",
            status=MovementsStatus.CREATED,
            products_catalog=[
                models.MovementProductsCatalog(
                    id_product_catalog=device.id, count=1, products=[u1]
                )
            ],
        ),
    )
    psvc = PostingService()
    psvc.add_one(p1, "admin")

    u2 = models.Product(
        id_product_catalog=device.id,
        id_storage=warehouse.id,
        id_owner=owner.id,
        serial_number="ATOM-2",
        count=1,
    )
    p2 = models.Posting(
        invoice_number=" DUP-88 ",
        movement=models.Movement(
            type=MovementsType.POSTING,
            id_user="admin",
            id_destination_storage=warehouse.id,
            id_destination_owner=owner.id,
            date="2026-08-01",
            status=MovementsStatus.CREATED,
            products_catalog=[
                models.MovementProductsCatalog(
                    id_product_catalog=device.id, count=1, products=[u2]
                )
            ],
        ),
    )
    with pytest.raises(ServiceError):
        psvc.add_one(p2, "admin")

    all_products = session.exec(
        select(models.Product).where(models.Product.serial_number == "ATOM-2")
    ).all()
    assert all_products == []
