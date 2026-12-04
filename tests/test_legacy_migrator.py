"""TS-55: Тести для мігратора старого складу (контури А/Б/В, USD, санітайзер,
дедуплікація з «брудною» БД, ідемпотентність, dry-run та AuditLog).
"""

from pathlib import Path

from sqlmodel import select

from TrifleSklad import models
from TrifleSklad.dao.storage import StorageDao
from TrifleSklad.dao_legacy import ProductDAO
from TrifleSklad.declared import MovementsStatus, MovementsType, StorageType
from TrifleSklad.services.audit import AuditService
from scripts.legacy_migrator import (
    AUDIT_SUMMARY_AUTO_MIGRATION,
    LegacySnapshot,
    NbuRatesProvider,
    SqlDumpSourceReader,
    run_migration,
)
from tests.conftest import make_movement, make_unit


def _make_rates(tmp_path: Path) -> NbuRatesProvider:
    rates_file = tmp_path / "rates.json"
    rates_file.write_text('{"2018-04-01": 26.3, "2020-06-15": 26.8}', encoding="utf-8")
    return NbuRatesProvider(rates_path=rates_file, allow_network=False)


def _sample_snapshot() -> LegacySnapshot:
    return LegacySnapshot(
        tovar_groups=[
            {"id": 1, "name": "Мережеве", "parent_id": None},
            {"id": 2, "name": "Дублікат", "parent_id": 1},
            {"id": 3, "name": "Дублікат", "parent_id": 1},  # внутрішній дубль підкатегорії
            {"id": 4, "name": "Кабель", "parent_id": None},
        ],
        tovar_templates=[
            {"id": 10, "name": "D-Link DES-3200-10", "code": "", "tovar_group_id": 2, "input_type": 1, "unit": 1},
            {"id": 11, "name": "TP-Link TL-SF1008D", "code": "", "tovar_group_id": 3, "input_type": 1, "unit": 1},
            {"id": 12, "name": "Оптика 8 волокон", "code": "", "tovar_group_id": 4, "input_type": 0, "unit": 2},
        ],
        suppliers=[
            {"id": 100, "name": "Депс-Телеком", "address": "Київ", "phones": "123", "remark": "", "email": "", "contact_person": ""},
        ],
        responsible_people=[
            {"id": 20, "first_name": "Володимир", "last_name": "Чернигін", "email": "", "phones": ""},
            {"id": 21, "first_name": "Володимир", "last_name": "Чернигін ", "email": "", "phones": ""},
        ],
        users=[
            {"id": 5, "login": "vgo", "f_name": "Острин", "name": "Валера", "email": ""},
        ],
        warehouses=[
            {"id": 6, "name": "склад Острина", "user_id": 5, "main": True},
        ],
        tech_fields=[
            {"id": 30, "name": "ТФ Центр", "address": "Центр 1", "user_id": 5},
        ],
        tovars=[
            # 1: USD серійний на складі
            {"id": 1001, "date": "2020-06-15 00:00:00", "serial_number": "SN-WH-USD", "price": 100.0, "count": 1, "currency": 2, "supplier_id": 100, "user_id": 5, "tovar_template_id": 10, "remark": "", "status": 1},
            # 2: метровий кабель на складі (бухта 150.5 м за ціною 12 грн/м)
            {"id": 1002, "date": "2020-06-15 00:00:00", "serial_number": "", "price": 12.0, "count": 150.5, "currency": 1, "supplier_id": 100, "user_id": 5, "tovar_template_id": 12, "remark": "", "status": 1},
            # 3: санітайзер штрихкоду на техплощадці (input_type=1, price=10364407240.0, порожній serial)
            {"id": 15585, "date": "2018-04-01 00:00:00", "serial_number": "", "price": 10364407240.0, "count": 1, "currency": 1, "supplier_id": 100, "user_id": 5, "tovar_template_id": 11, "remark": "", "status": 1},
            # 4: кабель на техплощадці (має бути ІГНОРОВАНИЙ — input_type=0)
            {"id": 1004, "date": "2018-04-01 00:00:00", "serial_number": "", "price": 10.0, "count": 50.0, "currency": 1, "supplier_id": 100, "user_id": 5, "tovar_template_id": 12, "remark": "", "status": 1},
            # 5: клієнтський активний серійник (видавався двічі: 2018 -> 2020)
            {"id": 1005, "date": "2018-04-01 00:00:00", "serial_number": "SN-CL-ACTIVE", "price": 0.0, "count": 1, "currency": 1, "supplier_id": 100, "user_id": 5, "tovar_template_id": 10, "remark": "", "status": 1},
            # 6: клієнтський серійник, який згодом повернувся й лежить на складі (SN-WH-USD уже в WH -> виключається!)
            {"id": 1006, "date": "2018-04-01 00:00:00", "serial_number": "SN-WH-USD", "price": 50.0, "count": 1, "currency": 1, "supplier_id": 100, "user_id": 5, "tovar_template_id": 10, "remark": "", "status": 1},
            # 7: клієнтський серійник, списаний пізніше
            {"id": 1007, "date": "2018-04-01 00:00:00", "serial_number": "SN-CL-WRITEOFF", "price": 500.0, "count": 1, "currency": 1, "supplier_id": 100, "user_id": 5, "tovar_template_id": 10, "remark": "", "status": 1},
        ],
        warehouse_tovars=[
            {"id": 501, "date": "2020-06-15", "tovar_id": 1001, "warehouse_id": None, "count": 1.0, "status": 1, "remark": ""},
            {"id": 502, "date": "2020-06-15", "tovar_id": 1002, "warehouse_id": 6, "count": 150.5, "status": 1, "remark": ""},
        ],
        tech_field_tovars=[
            {"id": 601, "tech_field_id": 30, "tovar_id": 15585, "status": 1, "count": 1.0, "date": "2018-04-02", "user_id": 5, "remark": "", "responsible_person_id": 20},
            {"id": 602, "tech_field_id": 30, "tovar_id": 1004, "status": 1, "count": 50.0, "date": "2018-04-02", "user_id": 5, "remark": "", "responsible_person_id": 21},  # витратник -> skip
        ],
        out_tovars=[
            # Старіша видача для SN-CL-ACTIVE
            {"id": 701, "date": "2018-05-01", "warehouse_id": 6, "tovar_id": 1005, "count": 1.0, "user_id": 5, "price": 0.0, "_name": None, "f_name": None, "remark": "", "status": 3, "currency": 1, "address": "Стара 1", "client_name": "Старий Клієнт", "agreement_number": "OLD-1"},
            # Новіша видача для SN-CL-ACTIVE (має бути обрана лише ця)
            {"id": 702, "date": "2020-06-16", "warehouse_id": 6, "tovar_id": 1005, "count": 1.0, "user_id": 5, "price": 0.0, "_name": None, "f_name": None, "remark": "", "status": 3, "currency": 1, "address": "Нова 5", "client_name": "Медикум", "agreement_number": "ДОГ-2020/5"},
            # SN-WH-USD виключиться, бо він на складі
            {"id": 703, "date": "2019-01-10", "warehouse_id": 6, "tovar_id": 1006, "count": 1.0, "user_id": 5, "price": 0.0, "_name": None, "f_name": None, "remark": "", "status": 3, "currency": 1, "address": "Якась", "client_name": "Клієнт Х", "agreement_number": ""},
            # SN-CL-WRITEOFF виключиться, бо потім status=2 (WRITE_OFF)
            {"id": 704, "date": "2019-01-10", "warehouse_id": 6, "tovar_id": 1007, "count": 1.0, "user_id": 5, "price": 0.0, "_name": None, "f_name": None, "remark": "", "status": 3, "currency": 1, "address": "Якась", "client_name": "Клієнт Х", "agreement_number": ""},
            {"id": 705, "date": "2019-02-15", "warehouse_id": 6, "tovar_id": 1007, "count": 1.0, "user_id": 5, "price": 0.0, "_name": None, "f_name": None, "remark": "", "status": 2, "currency": 1, "address": "", "client_name": "", "agreement_number": ""},
            # Кабель у клієнта — ігнорується
            {"id": 706, "date": "2020-06-16", "warehouse_id": 6, "tovar_id": 1002, "count": 10.0, "user_id": 5, "price": 0.0, "_name": None, "f_name": None, "remark": "", "status": 3, "currency": 1, "address": "", "client_name": "Медикум", "agreement_number": ""},
        ],
    )


def test_migrator_contours_usd_sanitizer_lot_pricing_and_audit(rx_session, session, tmp_path):
    rates = _make_rates(tmp_path)
    snap = _sample_snapshot()

    report = run_migration(session.get_bind(), snap, rates=rates)

    # Контур А: 2 (SN-WH-USD + 150.5 м кабелю), Б: 1 (15585, бо 1004 кабель відфільтровано), В: 1 (SN-CL-ACTIVE)
    assert report.contour_a_migrated == 2
    assert report.contour_b_migrated == 1
    assert report.contour_c_candidates == 1
    assert report.contour_c_migrated == 1

    # Дублікати підкатегорій «Дублікат» (2 і 3) злито в один запис; дублікати Чернигін (20 і 21) злито
    cats = session.exec(select(models.ProductCategory)).all()
    assert len([c for c in cats if c.title == "Дублікат"]) == 1

    # Усі одиниці виключені з бухобліку та належать «Старий склад»
    owner = session.exec(select(models.Owner).where(models.Owner.title == "Старий склад")).one()
    prods = session.exec(select(models.Product)).all()
    assert len(prods) == 4
    assert all(p.excluded_from_accounting is True and p.id_owner == owner.id for p in prods)

    # Санітайзер штрихкоду 10364407240
    san_prod = session.exec(
        select(models.Product).where(models.Product.serial_number == "10364407240")
    ).one()
    assert len(report.sanitized_tovars) == 1
    assert san_prod.storage.title == "ТФ Центр"

    # USD постачання (2020-06-15): 100 USD * 26.8 = 2680.00 грн, dollar_rate = 26.8
    usd_adm = session.exec(
        select(models.Admission).where(models.Admission.dollar_rate > 0)
    ).one()
    assert usd_adm.dollar_rate == 26.8
    assert usd_adm.movement.total_cost == 2680.0
    assert "USD" in usd_adm.movement.comment

    # Бухта кабелю 150.5 м * 12.0 = 1806.00 (no_fixed_capacity=True)
    bulk_prod = session.exec(
        select(models.Product).where(models.Product.count == 150.5)
    ).one()
    assert bulk_prod.product_catalog.no_fixed_capacity is True
    assert bulk_prod.product_catalog.divisible is True
    assert ProductDAO.get_acquisition_cost(bulk_prod.id) == 1806.0

    # Звіти працюють штатно на перенесених даних
    stock = ProductDAO.get_stock_grouped(accounting="excluded")
    assert len(stock) == 3

    # AuditLog містить підпис автоперенесення
    adm_history = AuditService().history_for("admissions", usd_adm.id)
    assert adm_history and adm_history[0][4] == AUDIT_SUMMARY_AUTO_MIGRATION
    cat_history = AuditService().history_for("products", bulk_prod.id_product_catalog)
    assert cat_history and cat_history[0][4] == AUDIT_SUMMARY_AUTO_MIGRATION


def test_migrator_dirty_db_dedup_idempotency_and_dry_run(rx_session, session, tmp_path):
    rates = _make_rates(tmp_path)
    snap = _sample_snapshot()

    # Попереднє «брудне» наповнення БД: постачальник, клієнт із договором 2026 р., існуючий серійник
    sup = models.Supplier(title="Депс-Телеком", edrpou="12345678")
    warehouse = models.Storage(title="склад Острина", type=StorageType.WAREHOUSE)
    client = models.Storage(title="Медикум", type=StorageType.CLIENT)
    owner_prod = models.Owner(title="Основний власник")
    worker = models.Worker(fio="Новий Працівник")
    cat_tpl = models.ProductCatalog(title="D-Link DES-3200-10", unit="шт", uniq=True, divisible=False)
    session.add_all([sup, warehouse, client, owner_prod, worker, cat_tpl])
    session.commit()

    # Існуючий живий серійник збігається з SN-WH-USD, плюс свіжа видача клієнту в 2026 р.
    existing_u = make_unit(session, cat_tpl, client, owner_prod, serial="SN-WH-USD")
    ci_2026 = make_movement(
        session,
        MovementsType.CLIENT_ISSUE,
        [existing_u],
        incoming_storage=warehouse,
        incoming_owner=owner_prod,
        destination_storage=client,
        destination_owner=owner_prod,
        date="2026-11-20",
        status=MovementsStatus.CLOSED,
    )
    session.add(
        models.ClientIssue(
            id=ci_2026.id,
            id_recipient=worker.id,
            contract_number="ДОГ-2026/999",
            installation_address="м. Дніпро, вул. Нова 1",
        )
    )
    session.commit()

    # 1. Dry-run НЕ змінює БД
    dry_report = run_migration(session.get_bind(), snap, rates=rates, dry_run=True)
    assert dry_report.dry_run is True
    assert dry_report.contour_a_candidates == 2
    assert len(session.exec(select(models.Product)).all()) == 1
    assert len(session.exec(select(models.Movement)).all()) == 1

    # 2. Реальний запуск
    report = run_migration(session.get_bind(), snap, rates=rates, dry_run=False)
    # SN-WH-USD пропущено через колізію у «брудній» БД; решта 3 одиниці перенесено
    assert len(report.skipped_existing_serials) == 1
    assert report.skipped_existing_serials[0]["serial_number"] == "SN-WH-USD"
    assert report.contour_a_migrated == 1
    assert report.contour_b_migrated == 1
    assert report.contour_c_migrated == 1

    # Постачальник «Депс-Телеком» і клієнт «Медикум» НЕ задубльовані
    assert len(session.exec(select(models.Supplier).where(models.Supplier.title == "Депс-Телеком")).all()) == 1
    assert len(session.exec(select(models.Storage).where(models.Storage.title == "Медикум")).all()) == 1

    # Клієнт «Медикум» зберіг договір 2026 року попри вставку 2020-го року з більшим Movement.id!
    contracts = StorageDao.get_latest_contracts_for_clients(session, [client.id])
    assert contracts[client.id] == ("ДОГ-2026/999", "м. Дніпро, вул. Нова 1")

    # 3. Повторний запуск — 100% ідемпотентний (0 нових одиниць та рухів)
    prod_count_before = len(session.exec(select(models.Product)).all())
    mov_count_before = len(session.exec(select(models.Movement)).all())

    report2 = run_migration(session.get_bind(), snap, rates=rates, dry_run=False)
    assert report2.contour_a_migrated == 0
    assert report2.contour_b_migrated == 0
    assert report2.contour_c_migrated == 0
    assert report2.admissions_created == 0
    assert len(session.exec(select(models.Product)).all()) == prod_count_before
    assert len(session.exec(select(models.Movement)).all()) == mov_count_before


def test_sql_dump_source_reader_parses_copy_block(tmp_path):
    dump_file = tmp_path / "mini.sql"
    dump_file.write_text(
        """
COPY public.tovar_groups (id, name, parent_id) FROM stdin;
1\tМережеве\\nобладнання\t\\N
2\tКомутатори\t1
\\.

COPY warehouses (id, name, user_id, main) FROM stdin;
6\tсклад Острина\t5\tt
\\.
""",
        encoding="utf-8",
    )
    snap = SqlDumpSourceReader(dump_file).read()
    assert len(snap.tovar_groups) == 2
    assert snap.tovar_groups[0]["name"] == "Мережеве\nобладнання"
    assert snap.tovar_groups[1]["parent_id"] == 1
    assert snap.warehouses[0]["main"] is True
