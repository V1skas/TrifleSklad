"""TS-55: Тести для самостійної операції «Оприбуткування поза постачанням» (POSTING)."""

from TrifleSklad import models, routes
from TrifleSklad.actions import Action
from TrifleSklad.dao_legacy import MovementDAO, PostingDAO
from TrifleSklad.services.product import ProductService
from TrifleSklad.services.reports.catalog_movements import CatalogMovementsReportService
from TrifleSklad.services.reports.stock_by_date import StockByDateReportService
from TrifleSklad.declared import MovementsStatus, MovementsType
from TrifleSklad.services.audit import AuditService
from TrifleSklad.services.movement_edit import FullEditPayload, MovementEditService
from TrifleSklad.services.nds_rate import NdsRateService
from TrifleSklad.services.payment_type import PaymentTypeService
from TrifleSklad.services.supplier import SupplierService
from TrifleSklad.states.catalog_movements_report import CatalogMovementsReportState, _sender_label
from tests.conftest import grant


def _make_posting(
    *,
    catalog: models.ProductCatalog,
    storage: models.Storage,
    owner: models.Owner,
    date: str = "2026-11-20",
    supplier_id=None,
    payment_type_id=None,
    nds_rate_id=None,
    flag_nds: bool = False,
    dollar_rate: float = 0.0,
    invoice_number=None,
    price: float = 500.0,
    serials=("SN-POST-1",),
):
    units = [
        models.Product(
            id_product_catalog=catalog.id,
            id_storage=storage.id,
            id_owner=owner.id,
            serial_number=sn,
            count=1.0,
        )
        for sn in serials
    ]
    movement = models.Movement(
        type=MovementsType.POSTING,
        id_user="admin",
        id_destination_storage=storage.id,
        id_destination_owner=owner.id,
        date=date,
        comment="Тестове оприбуткування",
        status=MovementsStatus.CLOSED,
        total_cost=round(len(units) * price, 2),
        products_catalog=[
            models.MovementProductsCatalog(
                id_product_catalog=catalog.id,
                count=len(units),
                price=price,
                products=units,
            )
        ],
    )
    return models.Posting(
        id_payment_type=payment_type_id,
        id_supplier=supplier_id,
        flag_nds=flag_nds,
        id_nds_rate=nds_rate_id,
        dollar_rate=dollar_rate,
        invoice_number=invoice_number,
        movement=movement,
    )


def test_posting_crud_optional_fields_and_audit(rx_session, session, catalog, places):
    _, device = catalog
    warehouse, _, _, owner, _ = places

    supplier = models.Supplier(title="Опціональний Постачальник")
    payment_type = models.PaymentType(title="Готівка")
    nds = models.NDSRate(title="ПДВ 20%", rate=20.0)
    session.add_all([supplier, payment_type, nds])
    session.commit()

    # 1. Створення БЕЗ постачальника та способу оплати
    p_min = _make_posting(
        catalog=device,
        storage=warehouse,
        owner=owner,
        date="2026-11-18",
        price=1200.0,
        serials=("SN-POST-A1", "SN-POST-A2"),
    )
    ok, msg, p_min_id = PostingDAO.add_one(p_min, "admin")
    assert ok, msg
    assert p_min_id > 0

    loaded = PostingDAO.get_by_id_with_all_relationship(str(p_min_id))
    assert loaded is not None
    assert loaded.id_supplier is None
    assert loaded.id_payment_type is None
    assert loaded.movement.type == MovementsType.POSTING
    assert len(loaded.movement.products_catalog[0].products) == 2

    # Аудит створення працює і коректно форматує порожнього постачальника/оплату
    history = AuditService().history_for("postings", p_min_id)
    assert len(history) == 1
    assert history[0][4] == "Створено"

    # 2. Створення ІЗ постачальником, оплатою, ПДВ і курсом долара
    p_full = _make_posting(
        catalog=device,
        storage=warehouse,
        owner=owner,
        date="2026-11-22",
        supplier_id=supplier.id,
        payment_type_id=payment_type.id,
        nds_rate_id=nds.id,
        flag_nds=True,
        dollar_rate=41.5,
        invoice_number="POST-001",
        price=2500.0,
        serials=("SN-POST-B1",),
    )
    ok2, msg2, p_full_id = PostingDAO.add_one(p_full, "admin")
    assert ok2, msg2

    # Перевірка унікальності номера накладної
    assert PostingDAO.is_invoice_number_exists("  POST-001 ") is True
    assert PostingDAO.is_invoice_number_exists("POST-001", exclude_id=p_full_id) is False

    # Фільтр supplier="none" знаходить тільки оприбуткування без постачальника
    _, none_items = PostingDAO.get_paginated(supplier="none")
    assert [it.id for it in none_items] == [p_min_id]

    _, sup_items = PostingDAO.get_paginated(supplier=str(supplier.id))
    assert [it.id for it in sup_items] == [p_full_id]

    # Маршрут перегляду руху коректний
    assert routes.movement_view_url(MovementsType.POSTING, p_min_id) == f"/movement/postings/view/{p_min_id}"

    # 3. Захист довідників від м'якого видалення при активному оприбуткуванні
    can_sup, reason_sup = SupplierService().can_delete(supplier.id)
    assert can_sup is False and "оприбуткувань" in reason_sup

    can_pt, reason_pt = PaymentTypeService().can_delete(payment_type.id)
    assert can_pt is False and "оприбуткуваннях" in reason_pt

    can_nds, reason_nds = NdsRateService().can_delete(nds.id)
    assert can_nds is False and "оприбуткуваннях" in reason_nds

    # 4. Видалення p_full має зняти блокування з довідників
    del_ok, del_msg = PostingDAO.delete_one(p_full_id, "admin", reason="Тест видалення")
    assert del_ok, del_msg
    assert SupplierService().can_delete(supplier.id)[0] is True
    assert PaymentTypeService().can_delete(payment_type.id)[0] is True
    assert NdsRateService().can_delete(nds.id)[0] is True


def test_posting_full_edit_and_reports_integration(rx_session, session, catalog, places):
    _, device = catalog
    warehouse, warehouse2, _, owner, _ = places
    grant(session, "admin", Action.POSTINGS_EDIT_FULL.value)

    supplier = models.Supplier(title="Сервіс-Постач")
    session.add(supplier)
    session.commit()

    p = _make_posting(
        catalog=device,
        storage=warehouse,
        owner=owner,
        date="2026-11-20",
        price=950.0,
        serials=("SN-RPT-1",),
    )
    ok, _, pid = PostingDAO.add_one(p, "admin")
    assert ok

    unit_id = p.movement.products_catalog[0].products[0].id

    # Вартість одиниці та історія цін каталогу бачать POSTING
    assert ProductService().get_acquisition_cost(unit_id) == 950.0
    prices_map = CatalogMovementsReportService().get_catalog_admission_prices([device.id])
    assert prices_map[device.id] == [(950.0, "2026-11-20")]

    # Наявність на дату: ДО 2026-11-20 одиниці ще немає, НА 2026-11-20 вона на складі
    before_stock = StockByDateReportService().get_stock_on_date_grouped(target_date="2026-11-19")
    assert before_stock == []
    on_date_stock = StockByDateReportService().get_stock_on_date_grouped(target_date="2026-11-20")
    assert len(on_date_stock) == 1 and on_date_stock[0][3] == 1

    # Звіт «Рух по каталогу ТМЦ» враховує POSTING у «Поставлено» та відображає «Поза постачанням»
    _, lines = CatalogMovementsReportService().get_movements_by_catalog(device.id)
    assert len(lines) == 1
    assert lines[0].line_cost == 950.0
    assert _sender_label(lines[0].movement, lines[0].supplier_title) == "Поза постачанням"

    rpt = CatalogMovementsReportState()
    rpt._reload()
    assert len(rpt.rows) == 1
    assert rpt.rows[0][4] == "1"  # delivered ("Поставлено")
    assert rpt.rows[0][9] == "950.00"  # last_price

    # Повне редагування через MovementEditService (зміна складу призначення та додавання постачальника)
    svc = MovementEditService()
    verdict = svc.editability(pid, MovementsType.POSTING, "admin")
    assert verdict.allowed is True

    svc.save_full(
        FullEditPayload(
            movement_id=pid,
            movement_type=MovementsType.POSTING,
            reason="Уточнення складу та постачальника",
            header={"id_destination_storage": warehouse2.id},
            child={"id_supplier": supplier.id},
            unit_plan=[(unit_id, None)],
            prices={device.id: 1100.0},
        ),
        "admin",
    )

    session.expire_all()
    moved_unit = session.get(models.Product, unit_id)
    assert moved_unit.id_storage == warehouse2.id
    updated_posting = session.get(models.Posting, pid)
    assert updated_posting.id_supplier == supplier.id

    _, lines_after = CatalogMovementsReportService().get_movements_by_catalog(device.id)
    assert lines_after[0].supplier_title == "Сервіс-Постач"
    assert _sender_label(lines_after[0].movement, lines_after[0].supplier_title) == "Сервіс-Постач"
    assert lines_after[0].line_cost == 1100.0


def test_update_sync_actions_grants_postings_to_uk_and_ru_super_admin(rx_session, session):
    from sqlmodel import select

    from update import sync_actions

    worker = models.Worker(fio="Адміністратор Тест")
    session.add(worker)
    session.flush()

    role_ru = models.Role(title="Супер-Администратор")
    role_uk = models.Role(title="Супер-Адміністратор")
    user_ru = models.User(
        login="su_ru_test",
        id_worker=worker.id,
        salt="s1",
        password_hash="h1",
        permissions_version=0,
        roles=[role_ru],
    )
    user_uk = models.User(
        login="su_uk_test",
        id_worker=worker.id,
        salt="s2",
        password_hash="h2",
        permissions_version=0,
        roles=[role_uk],
    )
    session.add_all([role_ru, role_uk, user_ru, user_uk])
    session.commit()

    sync_actions(session)

    expected_postings_codes = {
        Action.POSTINGS_CREATE.value,
        Action.POSTINGS_DELETE.value,
        Action.POSTINGS_EDIT.value,
        Action.POSTINGS_EDIT_FULL.value,
        Action.POSTINGS_LIST.value,
        Action.POSTINGS_VIEW.value,
        Action.POSTINGS_HISTORY.value,
        Action.POSTINGS_HISTORY_DETAIL.value,
    }
    db_codes = {row.code for row in session.exec(select(models.Action)).all()}
    assert expected_postings_codes <= db_codes

    session.expire_all()
    refreshed_ru = session.get(models.Role, role_ru.id)
    refreshed_uk = session.get(models.Role, role_uk.id)
    assert expected_postings_codes <= {a.code for a in refreshed_ru.actions}
    assert expected_postings_codes <= {a.code for a in refreshed_uk.actions}

    refreshed_u_ru = session.get(models.User, "su_ru_test")
    refreshed_u_uk = session.get(models.User, "su_uk_test")
    assert refreshed_u_ru.permissions_version >= 1
    assert refreshed_u_uk.permissions_version >= 1
