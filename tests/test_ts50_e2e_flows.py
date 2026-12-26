"""TS-50: наскрізний інтеграційний сценарій на одній БД:
Поступление -> Перемещение -> Заявка -> Выдача по заявке -> звірка 4 звітів ->
Отмена выдачи -> повторна звірка залишків, статусу заявки та історії одиниці."""

from TrifleSklad import models
from TrifleSklad.declared import MovementsStatus, MovementsType, RequestStatus, StorageType
from TrifleSklad.services.issue import IssueService
from TrifleSklad.services.movement import MovementService
from TrifleSklad.services.receipt import AdmissionService
from TrifleSklad.services.reports.catalog_movements import CatalogMovementsReportService
from TrifleSklad.services.reports.stock import StockReportService
from TrifleSklad.services.reports.stock_by_date import StockByDateReportService
from TrifleSklad.services.reports.units import UnitsReportService
from TrifleSklad.services.request import RequestService


def test_end_to_end_chain_and_all_four_reports(rx_session, session, catalog, places):
    cable, device = catalog
    warehouse, warehouse2, site, owner, _ = places
    worker = models.Worker(fio="Сидоренко С.С.")
    supplier = models.Supplier(title="Постачальник E2E")
    payment = models.PaymentType(title="Рахунок")
    session.add_all([worker, supplier, payment])
    session.commit()

    # 1. Поступление на warehouse
    adm_cable = models.Product(
        id_product_catalog=cable.id,
        id_storage=warehouse.id,
        id_owner=owner.id,
        count=100,
    )
    adm_dev = models.Product(
        id_product_catalog=device.id,
        id_storage=warehouse.id,
        id_owner=owner.id,
        serial_number="E2E-SN-1",
        count=1,
    )
    adm = AdmissionService().add_one(
        models.Admission(
            id_supplier=supplier.id,
            id_payment_type=payment.id,
            invoice_number="E2E-INV-1",
            flag_nds=False,
            movement=models.Movement(
                type=MovementsType.ADMISSION,
                id_user="admin",
                id_destination_storage=warehouse.id,
                id_destination_owner=owner.id,
                date="2026-08-01",
                status=MovementsStatus.CREATED,
                total_cost=1200.0,
                products_catalog=[
                    models.MovementProductsCatalog(
                        id_product_catalog=cable.id,
                        count=1,
                        price=200.0,
                        products=[adm_cable],
                    ),
                    models.MovementProductsCatalog(
                        id_product_catalog=device.id,
                        count=1,
                        price=1000.0,
                        products=[adm_dev],
                    ),
                ],
            ),
        ),
        "admin",
    )
    loaded_adm = AdmissionService().get_by_id_with_all_relationship(adm.id)
    cable_unit = next(
        pc.products[0]
        for pc in loaded_adm.movement.products_catalog
        if pc.id_product_catalog == cable.id
    )
    dev_unit = next(
        pc.products[0]
        for pc in loaded_adm.movement.products_catalog
        if pc.id_product_catalog == device.id
    )

    # 2. Перемещение обох одиниць на warehouse2
    tr = MovementService().add_one(
        {
            "type": MovementsType.MOVEMENT,
            "id_user": "admin",
            "id_incoming_storage": warehouse.id,
            "id_incoming_owner": owner.id,
            "id_destination_storage": warehouse2.id,
            "id_destination_owner": owner.id,
            "date": "2026-08-02",
            "status": MovementsStatus.CREATED,
            "movement_products_list": [cable_unit, dev_unit],
        },
        "admin",
    )
    assert tr.id is not None

    # 3. Заявка на видачу з прив'язаними одиницями
    req = RequestService().add_one(
        models.Request(
            type=MovementsType.ISSUE,
            id_author="admin",
            id_responsible=worker.id,
            id_destination_storage=site.id,
            date="2026-08-03",
            status=RequestStatus.NEW,
            comment="E2E заявка",
            products_catalog=[
                models.RequestProductsCatalog(id_product_catalog=cable.id, count=1),
                models.RequestProductsCatalog(id_product_catalog=device.id, count=1),
            ],
        ),
        "admin",
        position_units={cable.id: [cable_unit.id], device.id: [dev_unit.id]},
    )

    # 4. Видача за заявкою на site (і кабель, і роутер переїжджають на площадку без списання)
    iss = IssueService().add_one(
        models.Issue(
            id_recipient=worker.id,
            movement=models.Movement(
                type=MovementsType.ISSUE,
                id_user="admin",
                id_incoming_storage=warehouse2.id,
                id_incoming_owner=owner.id,
                id_destination_storage=site.id,
                id_destination_owner=owner.id,
                date="2026-08-05",
                status=MovementsStatus.CREATED,
                products_catalog=[
                    models.MovementProductsCatalog(
                        id_product_catalog=cable.id, count=1, products=[cable_unit]
                    ),
                    models.MovementProductsCatalog(
                        id_product_catalog=device.id, count=1, products=[dev_unit]
                    ),
                ],
            ),
        ),
        "admin",
        request_id=req.id,
    )
    session.expire_all()
    assert session.get(models.Request, req.id).status == RequestStatus.COMPLETED

    # 5. Звірка всіх 4 звітів
    stock_rows = StockReportService().get_stock_grouped()
    stock_by_cat = {r[0]: r[4] for r in stock_rows}
    # І кабель, і роутер знаходяться на площадці без списання
    assert stock_by_cat.get(cable.id) == 1
    assert stock_by_cat.get(device.id) == 1

    stock_no_sites = {
        r[0]: r[4]
        for r in StockReportService().get_stock_grouped(
            exclude_types=[StorageType.TECHNICAL_SITE]
        )
    }
    assert stock_no_sites.get(cable.id, 0) == 0

    cable_on_site = StockReportService().get_stock_units(cable.id, storage_id=site.id)
    assert [(u.id, u.id_storage) for u in cable_on_site] == [(cable_unit.id, site.id)]

    # На дату 2026-08-03 (після переміщення, до видачі) обидва на складі №2
    sbd_before = StockByDateReportService().get_stock_on_date_grouped(
        target_date="2026-08-03", storage_id=warehouse2.id
    )
    assert {r[0] for r in sbd_before} == {cable.id, device.id}

    # Units report показує активний роутер на site
    units_count = UnitsReportService().get_units_count(search="E2E-SN-1")
    assert units_count == 1
    _, units_page = UnitsReportService().get_units_paginated(search="E2E-SN-1", page=1, limit=10)
    assert units_page[0].id_storage == site.id

    # Catalog movements report містить постачання, переміщення та видачу
    _, dev_lines = CatalogMovementsReportService().get_movements_by_catalog(
        device.id, limit=None
    )
    assert {line.movement.id for line in dev_lines} == {adm.id, tr.id, iss.id}

    # 6. Відміна видачі -> залишки, статус заявки та історія одиниці
    MovementService().cancel_movement(
        iss.id, "admin", reason="E2E відкат", revert_stock=True, revert_request=True
    )
    session.expire_all()
    assert session.get(models.Product, cable_unit.id).is_deleted is False
    assert session.get(models.Product, cable_unit.id).id_storage == warehouse2.id
    assert session.get(models.Product, dev_unit.id).id_storage == warehouse2.id
    assert session.get(models.Request, req.id).status == RequestStatus.NEW
    assert session.get(models.Request, req.id).id_movement is None

    stock_after = {r[0]: r[4] for r in StockReportService().get_stock_grouped()}
    assert stock_after.get(cable.id) == 1
    assert stock_after.get(device.id) == 1

    hist = MovementService().get_history_by_product_id(dev_unit.id)
    assert {m.id for m in hist} == {adm.id, tr.id, iss.id}
