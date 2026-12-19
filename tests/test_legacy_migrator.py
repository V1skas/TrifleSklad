"""TS-55: Тести для мігратора старого складу (контури А/Б/В, USD, санітайзер,
дедуплікація з «брудною» БД, ідемпотентність, dry-run та AuditLog).
"""

import copy
import gzip
import io
from pathlib import Path

from sqlmodel import select

from TrifleSklad import models
from TrifleSklad.dao.storage import StorageDao
from TrifleSklad.services.product import ProductService
from TrifleSklad.services.reports.stock import StockReportService
from TrifleSklad.services.reports.stock_by_date import StockByDateReportService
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
            # 4: кабель на техплощадці (input_type=0 — переноситься як unit_tf_bulk)
            {"id": 1004, "date": "2018-04-01 00:00:00", "serial_number": "", "price": 10.0, "count": 50.0, "currency": 1, "supplier_id": 100, "user_id": 5, "tovar_template_id": 12, "remark": "Партія для магістралі", "status": 1},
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
            {"id": 602, "tech_field_id": 30, "tovar_id": 1004, "status": 1, "count": 50.0, "date": "2018-04-02", "user_id": 5, "remark": "Ввід у будинок", "responsible_person_id": 21},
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
            # Кабель у клієнта з тієї ж партії tovar_id=1002, що лежить на складі (переноситься як unit_out_bulk)
            {"id": 706, "date": "2020-06-16", "warehouse_id": 6, "tovar_id": 1002, "count": 10.0, "user_id": 5, "price": 0.0, "_name": None, "f_name": None, "remark": "Монтаж абоненту", "status": 3, "currency": 1, "address": "Нова 5", "client_name": "Медикум", "project_number": "118-20", "agreement_number": ""},
        ],
    )


def test_migrator_contours_usd_sanitizer_lot_pricing_and_audit(rx_session, session, tmp_path):
    rates = _make_rates(tmp_path)
    snap = _sample_snapshot()

    report = run_migration(session.get_bind(), snap, rates=rates)

    # Контур А: 2 (SN-WH-USD + 150.5 м кабелю), Б: 2 (15585 серійний + 50 м кабелю), В: 2 (SN-CL-ACTIVE + 10 м кабелю)
    assert report.contour_a_migrated == 2
    assert report.contour_a_serial_migrated == 1
    assert report.contour_a_bulk_migrated == 1
    assert report.contour_b_migrated == 2
    assert report.contour_b_serial_migrated == 1
    assert report.contour_b_bulk_migrated == 1
    assert report.contour_c_candidates == 2
    assert report.contour_c_migrated == 2
    assert report.contour_c_serial_migrated == 1
    assert report.contour_c_bulk_migrated == 1
    assert report.products_created == 6

    # Дублікати підкатегорій «Дублікат» (2 і 3) злито в один запис; дублікати Чернигін (20 і 21) злито
    cats = session.exec(select(models.ProductCategory)).all()
    assert len([c for c in cats if c.title == "Дублікат"]) == 1

    # Усі одиниці виключені з бухобліку та належать «Старий склад»
    owner = session.exec(select(models.Owner).where(models.Owner.title == "Старий склад")).one()
    prods = session.exec(select(models.Product)).all()
    assert len(prods) == 6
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

    # Бухта кабелю на складі 150.5 м * 12.0 = 1806.00, на ТФ 50.0 м * 10.0 = 500.00, у клієнта 10.0 м * 12.0 = 120.00
    bulk_prod = session.exec(
        select(models.Product).where(models.Product.count == 150.5)
    ).one()
    assert bulk_prod.product_catalog.no_fixed_capacity is True
    assert bulk_prod.product_catalog.divisible is True
    assert ProductService().get_acquisition_cost(bulk_prod.id) == 1806.0

    tf_bulk_prod = session.exec(
        select(models.Product).where(models.Product.count == 50.0)
    ).one()
    assert tf_bulk_prod.storage.title == "ТФ Центр"
    assert tf_bulk_prod.serial_number == ""
    assert ProductService().get_acquisition_cost(tf_bulk_prod.id) == 500.0

    cl_bulk_prod = session.exec(
        select(models.Product).where(models.Product.count == 10.0)
    ).one()
    assert cl_bulk_prod.storage.title == "Медикум"
    assert cl_bulk_prod.serial_number == ""
    assert ProductService().get_acquisition_cost(cl_bulk_prod.id) == 120.0

    # Звіти працюють штатно на перенесених даних (сумарний залишок кабелю 150.5 + 50 + 10 = 210.5 м у 3 одиницях)
    stock = StockReportService().get_stock_grouped(accounting="excluded")
    assert len(stock) == 3
    cable_stock = [row for row in stock if row[1] == "Оптика 8 волокон"][0]
    assert cable_stock[3] == 210.5
    assert cable_stock[4] == 3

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
    # SN-WH-USD пропущено через колізію у «брудній» БД; решта 5 одиниць перенесено
    assert len(report.skipped_existing_serials) == 1
    assert report.skipped_existing_serials[0]["serial_number"] == "SN-WH-USD"
    assert report.contour_a_migrated == 1
    assert report.contour_b_migrated == 2
    assert report.contour_c_migrated == 2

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
    dump_sql = """
COPY public.tovar_groups (id, name, parent_id) FROM stdin;
1\tМережеве\\nобладнання\t\\N
2\tКомутатори\t1
\\.

COPY warehouses (id, name, user_id, main) FROM stdin;
6\tсклад Острина\t5\tt
\\.
"""
    dump_file = tmp_path / "mini.sql"
    dump_file.write_text(dump_sql, encoding="utf-8")
    snap = SqlDumpSourceReader(dump_file, allow_empty=True).read()
    assert len(snap.tovar_groups) == 2
    assert snap.tovar_groups[0]["name"] == "Мережеве\nобладнання"
    assert snap.tovar_groups[1]["parent_id"] == 1
    assert snap.warehouses[0]["main"] is True

    # .sql.gz та '-' stdin
    gz_file = tmp_path / "mini.sql.gz"
    with gzip.open(gz_file, "wt", encoding="utf-8") as fh:
        fh.write(dump_sql)
    snap_gz = SqlDumpSourceReader(gz_file, allow_empty=True).read()
    assert snap_gz.tovar_groups == snap.tovar_groups

    snap_stdin = SqlDumpSourceReader("-", stdin_stream=io.StringIO(dump_sql), allow_empty=True).read()
    assert snap_stdin.warehouses == snap.warehouses


def test_sql_dump_source_reader_applies_sql_delta_dml(tmp_path):
    base_file = tmp_path / "base.sql"
    base_file.write_text(
        """
SET statement_timeout = 0;
COPY public.tovar_groups (id, name, parent_id) FROM stdin;
1\tКабель\t\\N
99\tТимчасова\t\\N
\\.
COPY public.tovar_templates (id, name, code, tovar_group_id, input_type, unit) FROM stdin;
12\tОптика 8в\t\t1\t0\t2
\\.
COPY public.warehouses (id, name, user_id, main) FROM stdin;
6\tсклад Острина\t5\tt
\\.
COPY public.tovars (id, date, serial_number, price, count, currency, supplier_id, user_id, tovar_template_id, created_at, updated_at, warranty_expire_date, remark, status) FROM stdin;
1002\t2020-06-15 00:00:00\t\t12\t150.5\t1\t\\N\t5\t12\t\\N\t\\N\t\\N\t\t1
\\.
COPY public.warehouse_tovars (id, date, tovar_id, warehouse_id, count, status, remark) FROM stdin;
502\t2020-06-15\t1002\t6\t150.5\t1\t
\\.
""",
        encoding="utf-8",
    )

    delta_gz = tmp_path / "delta.sql.gz"
    with gzip.open(delta_gz, "wt", encoding="utf-8") as fh:
        fh.write(
            """
-- Позиційний INSERT без списку колонок, E'...' з ';' та лапками, PG type casts, ON CONFLICT
SELECT pg_catalog.setval('public.tovars_id_seq', 2001, true);
INSERT INTO public.tovars VALUES
  (2001, '2026-12-08 10:00:00'::timestamp without time zone, ''::character varying, 15.0, 40.0, 1, NULL, 5, 12, NULL, NULL, NULL, E'Бухта; \\'нова\\'\\nрядок 2', 1)
ON CONFLICT DO NOTHING;
INSERT INTO "warehouse_tovars" (id, date, tovar_id, warehouse_id, count, status, remark)
VALUES (599, '2026-12-08', 2001, 6, 40.0, 1, 'Нова бухта');
UPDATE ONLY public.warehouse_tovars SET count = 100.5::numeric(10, 2), updated_at = '2026-12-08' WHERE id = 502;
DELETE FROM public.tovar_groups WHERE id = 99;
"""
        )

    snap = SqlDumpSourceReader([base_file, delta_gz]).read()
    assert [g["id"] for g in snap.tovar_groups] == [1]
    wt_by_id = {r["id"]: r for r in snap.warehouse_tovars}
    assert wt_by_id[502]["count"] == 100.5
    assert wt_by_id[599]["count"] == 40.0
    t_by_id = {r["id"]: r for r in snap.tovars}
    assert t_by_id[2001]["remark"] == "Бухта; 'нова'\nрядок 2"


def test_nbu_rates_manual_and_fallback_warning(tmp_path):
    rates = NbuRatesProvider(
        rates_path=_make_rates(tmp_path).rates_path,
        allow_network=False,
        manual_rates={"2026-12-12": 42.5},
    )
    assert rates.get_rate("2026-12-12") == (42.5, "2026-12-12")
    assert rates.fallback_warnings == []

    # 2026-12-15 немає ані в manual, ані в rates.json (остання 2020-06-15 -> gap > 4 днів)
    val, fb = rates.get_rate("2026-12-15")
    assert val == 26.8 and fb == "2020-06-15"
    assert len(rates.fallback_warnings) == 1
    assert rates.fallback_warnings[0]["requested_date"] == "2026-12-15"


def test_migrator_two_pass_delta_transitions_split_and_prod_guard(rx_session, session, tmp_path):
    rates = NbuRatesProvider(
        rates_path=_make_rates(tmp_path).rates_path,
        allow_network=False,
        manual_rates={"2026-12-12": 42.5},
    )
    snap1 = _sample_snapshot()
    # Додаємо ще один серійний на склад, щоб перевірити захист позицій, змінених у новій БД
    snap1.tovars.append(
        {
            "id": 1008,
            "date": "2020-06-15 00:00:00",
            "serial_number": "SN-TOUCHED-PROD",
            "price": 100.0,
            "count": 1,
            "currency": 1,
            "supplier_id": 100,
            "user_id": 5,
            "tovar_template_id": 10,
            "remark": "",
            "status": 1,
        }
    )
    snap1.warehouse_tovars.append(
        {"id": 503, "date": "2020-06-15", "tovar_id": 1008, "warehouse_id": 6, "count": 1.0, "status": 1, "remark": ""}
    )

    rep1 = run_migration(session.get_bind(), snap1, rates=rates)
    assert rep1.contour_a_migrated == 3

    # Продуктовий користувач (навіть під логіном 'admin') перемістив SN-TOUCHED-PROD на ТФ у новій БД
    touched_p = session.exec(
        select(models.Product).where(models.Product.serial_number == "SN-TOUCHED-PROD")
    ).one()
    wh_st = session.exec(
        select(models.Storage).where(models.Storage.type == StorageType.WAREHOUSE)
    ).first()
    tf_st = session.exec(
        select(models.Storage).where(models.Storage.type == StorageType.TECHNICAL_SITE)
    ).first()
    prod_mov = make_movement(
        session,
        MovementsType.ISSUE,
        [touched_p],
        incoming_storage=wh_st,
        incoming_owner=touched_p.owner,
        destination_storage=tf_st,
        destination_owner=touched_p.owner,
        date="2026-12-04",
        status=MovementsStatus.CLOSED,
    )
    touched_p.id_storage = tf_st.id
    session.add(touched_p)
    session.commit()
    assert prod_mov.id > 0

    # Формуємо доповнений дамп (Pass 2)
    snap2 = copy.deepcopy(snap1)
    # 1) SN-WH-USD: пішов зі складу на техплощадку 2026-12-05
    snap2.warehouse_tovars[0]["count"] = 0.0
    snap2.tech_field_tovars.append(
        {
            "id": 603,
            "tech_field_id": 30,
            "tovar_id": 1001,
            "status": 1,
            "count": 1.0,
            "date": "2026-12-05",
            "user_id": 5,
            "remark": "",
            "responsible_person_id": 20,
        }
    )
    # 2) 15585 (10364407240): повернувся з ТФ під клонованим tovar_id=2001 і виданий клієнту 2026-12-06
    snap2.tech_field_tovars[0]["status"] = 2
    snap2.tovars.append(
        {
            "id": 2001,
            "date": "2018-04-01 00:00:00",
            "serial_number": "10364407240",
            "price": 0.0,
            "count": 1,
            "currency": 1,
            "supplier_id": 100,
            "user_id": 5,
            "tovar_template_id": 11,
            "remark": "",
            "status": 1,
        }
    )
    snap2.out_tovars.append(
        {
            "id": 707,
            "date": "2026-12-06",
            "warehouse_id": 6,
            "tovar_id": 2001,
            "count": 1.0,
            "user_id": 5,
            "price": 0.0,
            "_name": None,
            "f_name": None,
            "remark": "",
            "status": 3,
            "currency": 1,
            "address": "Дельтова 9",
            "client_name": "Клієнт Дельта",
            "agreement_number": "Д-2026",
        }
    )
    # 3) Кабель 150.5 м -> зменшився до 100.5 м на 2026-12-10
    snap2.warehouse_tovars[1]["count"] = 100.5
    snap2.warehouse_tovars[1]["updated_at"] = "2026-12-10"
    # 4) SN-CL-ACTIVE -> списаний (status=2) 2026-12-07
    snap2.out_tovars.append(
        {
            "id": 708,
            "date": "2026-12-07",
            "warehouse_id": 6,
            "tovar_id": 1005,
            "count": 1.0,
            "user_id": 5,
            "price": 0.0,
            "_name": None,
            "f_name": None,
            "remark": "",
            "status": 2,
            "currency": 1,
            "address": "",
            "client_name": "",
            "agreement_number": "",
        }
    )
    # 5) SN-TOUCHED-PROD списаний у старій БД -> але змінений у прод-БД, має пропуститися!
    snap2.warehouse_tovars[2]["count"] = 0.0
    snap2.out_tovars.append(
        {
            "id": 709,
            "date": "2026-12-08",
            "warehouse_id": 6,
            "tovar_id": 1008,
            "count": 1.0,
            "user_id": 5,
            "price": 0.0,
            "_name": None,
            "f_name": None,
            "remark": "",
            "status": 2,
            "currency": 1,
            "address": "",
            "client_name": "",
            "agreement_number": "",
        }
    )
    # 6) Нова USD-позиція в дельті за ручним курсом 2026-12-12=42.5
    snap2.tovars.append(
        {
            "id": 2002,
            "date": "2026-12-12 00:00:00",
            "serial_number": "SN-NEW-DELTA",
            "price": 10.0,
            "count": 1,
            "currency": 2,
            "supplier_id": 100,
            "user_id": 5,
            "tovar_template_id": 10,
            "remark": "",
            "status": 1,
        }
    )
    snap2.warehouse_tovars.append(
        {"id": 504, "date": "2026-12-12", "tovar_id": 2002, "warehouse_id": 6, "count": 1.0, "status": 1, "remark": ""}
    )

    rep2 = run_migration(session.get_bind(), snap2, rates=rates)
    session.expire_all()
    assert rep2.delta_relocated == 2  # SN-WH-USD (WH->TF) + 10364407240 (TF->CL)
    assert rep2.delta_bulk_adjusted == 1  # кабель 150.5 -> 100.5
    assert rep2.delta_written_off == 1  # SN-CL-ACTIVE
    assert rep2.skipped_prod_modified_units == 1  # SN-TOUCHED-PROD захищено
    assert rep2.contour_a_migrated == 1  # SN-NEW-DELTA

    # Перевіряємо нові позиції та переходи в БД
    sn_wh_usd = session.exec(select(models.Product).where(models.Product.serial_number == "SN-WH-USD")).one()
    assert sn_wh_usd.storage.title == "ТФ Центр"

    san_p = session.exec(select(models.Product).where(models.Product.serial_number == "10364407240")).one()
    assert san_p.storage.title == "Клієнт Дельта"

    cl_wo = session.exec(select(models.Product).where(models.Product.serial_number == "SN-CL-ACTIVE")).one()
    assert cl_wo.is_deleted is True

    touched_after = session.exec(
        select(models.Product).where(models.Product.serial_number == "SN-TOUCHED-PROD")
    ).one()
    assert touched_after.is_deleted is False
    assert touched_after.id_storage == tf_st.id

    # Історичні звіти по бухті на складі: на 2026-12-05 -> 150.5 м (всього 210.5 м), на 2026-12-10 -> 100.5 м (всього 160.5 м)
    stock_before_wh = StockByDateReportService().get_stock_on_date_grouped(
        target_date="2026-12-05", storage_id=wh_st.id, search="Оптика 8 волокон", accounting="excluded"
    )
    stock_after_wh = StockByDateReportService().get_stock_on_date_grouped(
        target_date="2026-12-10", storage_id=wh_st.id, search="Оптика 8 волокон", accounting="excluded"
    )
    assert stock_before_wh[0][3] == 150.5
    assert stock_after_wh[0][3] == 100.5

    stock_before_all = StockByDateReportService().get_stock_on_date_grouped(
        target_date="2026-12-05", search="Оптика 8 волокон", accounting="excluded"
    )
    stock_after_all = StockByDateReportService().get_stock_on_date_grouped(
        target_date="2026-12-10", search="Оптика 8 волокон", accounting="excluded"
    )
    assert stock_before_all[0][3] == 210.5
    assert stock_after_all[0][3] == 160.5

    # Нова USD позиція за ручним курсом 2026-12-12=42.5: 10 * 42.5 = 425.00
    new_p = session.exec(select(models.Product).where(models.Product.serial_number == "SN-NEW-DELTA")).one()
    assert ProductService().get_acquisition_cost(new_p.id) == 425.0

    # Pass 3 (повторний прогін того самого snap2): 0 змін!
    movs_before = len(session.exec(select(models.Movement)).all())
    rep3 = run_migration(session.get_bind(), snap2, rates=rates)
    assert rep3.delta_relocated == 0
    assert rep3.delta_bulk_adjusted == 0
    assert rep3.delta_written_off == 0
    assert rep3.contour_a_migrated == 0
    assert rep3.contour_b_migrated == 0
    assert rep3.contour_c_migrated == 0
    assert len(session.exec(select(models.Movement)).all()) == movs_before


def test_migrator_prod_backfill_bulk_b_and_c_preserves_prod_edits_and_is_idempotent(
    rx_session, session, tmp_path
):
    """Імітує стан прод-БД після старого мігратора (без несерійки Контурів Б і В),
    користувацькі правки в проді (новий рух, скасування мігрованої видачі, редагування в AuditLog,
    часткове списання складської бухти), потім безпечний донакат несерійки Б/В і повторний no-op запуск.
    """
    rates = _make_rates(tmp_path)

    # 1. Стан після першого прод-прогону (стара версія переносила лише серійні Б/В та складський Контур А)
    snap_prod_v1 = _sample_snapshot()
    snap_prod_v1.tovars.append(
        {
            "id": 1009,
            "date": "2020-06-15 00:00:00",
            "serial_number": "SN-PROD-MOVED",
            "price": 200.0,
            "count": 1,
            "currency": 1,
            "supplier_id": 100,
            "user_id": 5,
            "tovar_template_id": 10,
            "remark": "",
            "status": 1,
        }
    )
    snap_prod_v1.warehouse_tovars.append(
        {"id": 509, "date": "2020-06-15", "tovar_id": 1009, "warehouse_id": 6, "count": 1.0, "status": 1, "remark": ""}
    )
    # Прибираємо несерійні Б і В, щоб відтворити точний стан прод-БД до оновлення мігратора
    snap_prod_v1.tech_field_tovars = [r for r in snap_prod_v1.tech_field_tovars if r["id"] == 601]
    snap_prod_v1.out_tovars = [r for r in snap_prod_v1.out_tovars if r["id"] != 706]

    rep_v1 = run_migration(session.get_bind(), snap_prod_v1, rates=rates)
    assert rep_v1.contour_a_migrated == 3  # SN-WH-USD, SN-PROD-MOVED, 150.5 м кабелю (tovar_id=1002)
    assert rep_v1.contour_b_serial_migrated == 1
    assert rep_v1.contour_b_bulk_migrated == 0
    assert rep_v1.contour_c_serial_migrated == 1
    assert rep_v1.contour_c_bulk_migrated == 0

    wh_st = session.exec(
        select(models.Storage).where(models.Storage.type == StorageType.WAREHOUSE)
    ).one()
    tf_st = session.exec(
        select(models.Storage).where(models.Storage.title == "ТФ Центр")
    ).one()

    # 2. Імітуємо правки користувачів у новій прод-БД:
    # 2а) Користувач видав SN-PROD-MOVED новим рухом на техплощадку
    p_moved = session.exec(
        select(models.Product).where(models.Product.serial_number == "SN-PROD-MOVED")
    ).one()
    make_movement(
        session,
        MovementsType.ISSUE,
        [p_moved],
        incoming_storage=wh_st,
        incoming_owner=p_moved.owner,
        destination_storage=tf_st,
        destination_owner=p_moved.owner,
        date="2026-12-10",
        status=MovementsStatus.CLOSED,
    )
    p_moved.id_storage = tf_st.id
    session.add(p_moved)

    # 2б) Користувач СКАСУВАВ мігровану видачу (ISSUE) серійника 10364407240 -> одиниця повернулась на склад без нового Movement.id!
    p_canceled_iss = session.exec(
        select(models.Product).where(models.Product.serial_number == "10364407240")
    ).one()
    iss_mov = session.exec(
        select(models.Movement)
        .join(models.MovementProductsCatalog, models.MovementProductsCatalog.id_movement == models.Movement.id)
        .join(models.MovementProducts, models.MovementProducts.id_movement_product == models.MovementProductsCatalog.id)
        .where(models.MovementProducts.id_product == p_canceled_iss.id)
        .where(models.Movement.type == MovementsType.ISSUE)
    ).one()
    iss_mov.status = MovementsStatus.CANCELED
    p_canceled_iss.id_storage = wh_st.id
    session.add(iss_mov)
    session.add(p_canceled_iss)

    # 2в) Користувач відредагував мігровану видачу клієнту SN-CL-ACTIVE in-place (запис update в AuditLog)
    p_edited_ci = session.exec(
        select(models.Product).where(models.Product.serial_number == "SN-CL-ACTIVE")
    ).one()
    ci_mov = session.exec(
        select(models.Movement)
        .join(models.MovementProductsCatalog, models.MovementProductsCatalog.id_movement == models.Movement.id)
        .join(models.MovementProducts, models.MovementProducts.id_movement_product == models.MovementProductsCatalog.id)
        .where(models.MovementProducts.id_product == p_edited_ci.id)
        .where(models.Movement.type == MovementsType.CLIENT_ISSUE)
    ).one()
    other_client = models.Storage(
        title="Новий Клієнт Прод",
        type=StorageType.CLIENT,
        id_responsible=wh_st.id_responsible,
    )
    session.add(other_client)
    session.flush()
    ci_mov.id_destination_storage = other_client.id
    p_edited_ci.id_storage = other_client.id
    session.add(ci_mov)
    session.add(p_edited_ci)
    session.add(
        models.AuditLog(
            id_user="admin",
            action="update",
            table_name="client_issues",
            record_id=str(ci_mov.id),
            changes='{"summary": "Ручна правка клієнта в проді"}',
        )
    )

    # 2г) Користувач відділив 30.5 м від складської бухти кабелю tovar_id=1002 (залишилось 120.0 м)
    p_wh_cable = session.exec(
        select(models.Product).where(models.Product.count == 150.5)
    ).one()
    p_wh_cable.count = 120.0
    prod_shard = models.Product(
        serial_number="",
        id_product_catalog=p_wh_cable.id_product_catalog,
        id_storage=tf_st.id,
        id_owner=p_wh_cable.id_owner,
        id_parent=p_wh_cable.id,
        count=30.5,
        is_deleted=False,
        excluded_from_accounting=True,
    )
    session.add(p_wh_cable)
    session.add(prod_shard)
    session.commit()

    # 3. Повний дамп із несерійними видачами Контурів Б і В (зокрема кілька видач з тієї ж партії tovar_id=1002,
    #    порожній client_name та пізніший продаж/списання status=2 по tovar_id=1002, який НЕ повинен відфільтрувати несерійку!)
    snap_full = copy.deepcopy(snap_prod_v1)
    snap_full.tech_field_tovars.extend(
        [
            {"id": 602, "tech_field_id": 30, "tovar_id": 1004, "status": 1, "count": 50.0, "date": "2018-04-02", "user_id": 5, "remark": "Магістраль А", "responsible_person_id": 20},
            {"id": 603, "tech_field_id": 30, "tovar_id": 1002, "status": 1, "count": 25.0, "date": "2020-06-20", "user_id": 5, "remark": "Резерв Б", "responsible_person_id": 20},
        ]
    )
    snap_full.out_tovars.extend(
        [
            {"id": 706, "date": "2020-06-16", "warehouse_id": None, "tovar_id": 1002, "count": 10.0, "user_id": 5, "price": 0.0, "_name": None, "f_name": None, "remark": "Абонент 1", "status": 3, "currency": 1, "address": "Вул. 1", "client_name": "Медикум", "project_number": "PRJ-1", "agreement_number": "Д-1"},
            {"id": 710, "date": "2020-06-18", "warehouse_id": None, "tovar_id": 1002, "count": 35.0, "user_id": 5, "price": 0.0, "_name": None, "f_name": None, "remark": "Абонент без назви", "status": 3, "currency": 1, "address": "Вул. 2", "client_name": "   ", "project_number": "", "agreement_number": ""},
            # Списання частини тієї ж партії tovar_id=1002 у 2025 р. — НЕ повинно зачіпати ані клієнтські несерійні видачі, ані складську бухту!
            {"id": 711, "date": "2025-01-10", "warehouse_id": 6, "tovar_id": 1002, "count": 5.0, "user_id": 5, "price": 0.0, "_name": None, "f_name": None, "remark": "Обрізки", "status": 2, "currency": 1, "address": "", "client_name": "", "project_number": "", "agreement_number": ""},
        ]
    )

    rep_backfill = run_migration(session.get_bind(), snap_full, rates=rates)
    session.expire_all()

    # Перевіряємо: старі контури не зачеплені, жодних дельта-рухів по прод-змінених одиницях не створено
    assert rep_backfill.contour_a_migrated == 0
    assert rep_backfill.contour_b_serial_migrated == 0
    assert rep_backfill.contour_c_serial_migrated == 0
    assert rep_backfill.delta_relocated == 0
    assert rep_backfill.delta_bulk_adjusted == 0
    assert rep_backfill.delta_written_off == 0
    assert rep_backfill.categories_created == 0
    assert rep_backfill.suppliers_created == 0
    assert rep_backfill.workers_created == 0

    # Дозалито рівно 2 несерійні позиції ТФ і 2 несерійні позиції клієнтів
    assert rep_backfill.contour_b_bulk_migrated == 2
    assert rep_backfill.contour_c_bulk_migrated == 2
    assert rep_backfill.products_created == 4
    assert rep_backfill.empty_client_name_rows == 1
    # 2 партії tovars.id (1004 та 1002) -> рівно 2 нових ADMISSION, 2 ISSUE (1-до-1), 2 CLIENT_ISSUE (1-до-1)
    assert rep_backfill.admissions_created == 2
    assert rep_backfill.issues_created == 2
    assert rep_backfill.client_issues_created == 2

    # Усі 4 прод-правки користувачів залишились абсолютно недоторканими
    assert session.get(models.Product, p_moved.id).id_storage == tf_st.id
    assert session.get(models.Product, p_canceled_iss.id).id_storage == wh_st.id
    assert session.get(models.Movement, iss_mov.id).status == MovementsStatus.CANCELED
    assert session.get(models.Product, p_edited_ci.id).id_storage == other_client.id
    assert session.get(models.Product, p_wh_cable.id).count == 120.0
    assert session.get(models.Product, p_wh_cable.id).is_deleted is False

    # Порожній client_name потрапив у «Невідомий клієнт (архів)»
    unknown_cl = session.exec(
        select(models.Storage).where(models.Storage.title == "Невідомий клієнт (архів)")
    ).one()
    p_unknown_cl = session.exec(
        select(models.Product)
        .where(models.Product.id_storage == unknown_cl.id)
        .where(models.Product.count == 35.0)
    ).one()
    assert ProductService().get_acquisition_cost(p_unknown_cl.id) == 420.0  # 35.0 * 12.0 грн

    # 4. Повторний запуск (Pass 3) по тому самому дампу — 100% no-op
    total_prods = len(session.exec(select(models.Product)).all())
    total_movs = len(session.exec(select(models.Movement)).all())
    total_audits = len(session.exec(select(models.AuditLog)).all())
    total_maps = len(session.exec(select(models.LegacyMigrationMap)).all())

    rep_noop = run_migration(session.get_bind(), snap_full, rates=rates)
    assert rep_noop.products_created == 0
    assert rep_noop.contour_a_migrated == 0
    assert rep_noop.contour_b_migrated == 0
    assert rep_noop.contour_c_migrated == 0
    assert rep_noop.admissions_created == 0
    assert rep_noop.issues_created == 0
    assert rep_noop.client_issues_created == 0
    assert rep_noop.audit_logs_created == 0
    assert len(session.exec(select(models.Product)).all()) == total_prods
    assert len(session.exec(select(models.Movement)).all()) == total_movs
    assert len(session.exec(select(models.AuditLog)).all()) == total_audits
    assert len(session.exec(select(models.LegacyMigrationMap)).all()) == total_maps


def test_migrator_bulk_remarks_yaml_project_number_one_to_one_and_indivisible_unfold(
    rx_session, session, tmp_path
):
    """Перевіряє:
    - декодування Rails-YAML !binary та очищення порожніх '--- - \"\"' у remark;
    - збереження remark видачі + remark партії tovars + project_number у 1-до-1 документах ISSUE / CLIENT_ISSUE;
    - групування ADMISSION по tovars.id із конвертацією USD;
    - ігнорування рядків із count <= 0 або None;
    - розгортання count=N у N одиниць Product(count=1.0) для конфліктного дубля шаблонів (input_type=1 + input_type=0).
    """
    rates = _make_rates(tmp_path)
    # "Пимонов Денис" у UTF-8 base64 (реальний формат зі старого складу)
    yaml_binary_remark = "--- \n- !binary |\n  0J/QuNC80L7QvdC+0LIg0JTQtdC90LjRgQ==\n\n"
    yaml_empty_remark = '--- \n- ""\n'

    snap = LegacySnapshot(
        tovar_groups=[{"id": 1, "name": "Пасивне обладнання", "parent_id": None}],
        tovar_templates=[
            # Дубль назви з різним input_type (як Сплиттер PLC1*16: 646=1 і 647=0 у реальному дампі)
            {"id": 646, "name": "Сплиттер PLC1*16", "code": "", "tovar_group_id": 1, "input_type": 1, "unit": 1},
            {"id": 647, "name": "Сплиттер  PLC1*16", "code": "", "tovar_group_id": 1, "input_type": 0, "unit": 1},
            # Звичайний несерійний кабель
            {"id": 12, "name": "Вита пара UTP", "code": "", "tovar_group_id": 1, "input_type": 0, "unit": 2},
        ],
        suppliers=[
            {"id": 100, "name": "Постачальник 1", "address": "", "phones": "", "remark": "", "email": "", "contact_person": ""},
        ],
        responsible_people=[
            {"id": 20, "first_name": "Іван", "last_name": "Іванов", "email": "", "phones": ""},
        ],
        users=[
            {"id": 5, "login": "vgo", "f_name": "Острин", "name": "Валера", "email": ""},
        ],
        warehouses=[
            {"id": 6, "name": "склад Острина", "user_id": 5, "main": True},
        ],
        tech_fields=[
            {"id": 30, "name": "ТФ Північ", "address": "Північна 1", "user_id": 5},
        ],
        tovars=[
            # Партія кабелю в USD (0.50 USD/м * 26.8 = 13.40 грн/м) з приміткою партії
            {
                "id": 3001,
                "date": "2020-06-15 00:00:00",
                "serial_number": "",
                "price": 0.50,
                "count": 305,
                "currency": 2,
                "supplier_id": 100,
                "user_id": 5,
                "tovar_template_id": 12,
                "remark": "Бухта Одескабель",
                "status": 1,
            },
            # Партія сплітерів за несерійним шаблоном 647 (ціна 150 грн/шт)
            {
                "id": 3002,
                "date": "2020-06-15 00:00:00",
                "serial_number": "",
                "price": 150.0,
                "count": 10,
                "currency": 1,
                "supplier_id": 100,
                "user_id": 5,
                "tovar_template_id": 647,
                "remark": "",
                "status": 1,
            },
        ],
        warehouse_tovars=[],
        tech_field_tovars=[
            # Дві видачі в один день на ту саму ТФ і того самого відповідального -> мають створити 2 окремих ISSUE!
            {"id": 801, "tech_field_id": 30, "tovar_id": 3001, "status": 1, "count": 20.0, "date": "2020-06-16", "user_id": 5, "remark": yaml_binary_remark, "responsible_person_id": 20},
            {"id": 802, "tech_field_id": 30, "tovar_id": 3001, "status": 1, "count": 15.0, "date": "2020-06-16", "user_id": 5, "remark": yaml_empty_remark, "responsible_person_id": 20},
            # Конфліктний шаблон 647 із count=4 -> розгортається у 4 одиниці Product(count=1.0)
            {"id": 803, "tech_field_id": 30, "tovar_id": 3002, "status": 1, "count": 4.0, "date": "2020-06-17", "user_id": 5, "remark": "Вузлова шафа №3", "responsible_person_id": 20},
            # Невалідні count <= 0 та None -> ігноруються
            {"id": 804, "tech_field_id": 30, "tovar_id": 3001, "status": 1, "count": 0.0, "date": "2020-06-17", "user_id": 5, "remark": "Нуль", "responsible_person_id": 20},
            {"id": 805, "tech_field_id": 30, "tovar_id": 3001, "status": 1, "count": None, "date": "2020-06-17", "user_id": 5, "remark": "Пусто", "responsible_person_id": 20},
        ],
        out_tovars=[
            # Дві видачі в один день одному клієнту -> 2 окремих CLIENT_ISSUE зі своїми примітками та project_number
            {"id": 901, "date": "2020-06-18", "warehouse_id": None, "tovar_id": 3001, "count": 30.0, "user_id": 5, "price": 0.0, "_name": None, "f_name": None, "remark": "Підключення офісу 1", "status": 3, "currency": 1, "address": "Соборна 10", "client_name": "ТОВ Альфа", "project_number": "118-10", "agreement_number": ""},
            {"id": 902, "date": "2020-06-18", "warehouse_id": None, "tovar_id": 3001, "count": 12.5, "user_id": 5, "price": 0.0, "_name": None, "f_name": None, "remark": "Підключення офісу 2", "status": 3, "currency": 1, "address": "Соборна 10", "client_name": "ТОВ Альфа", "project_number": "", "agreement_number": "ДОГ-77"},
            # count <= 0 та None у клієнтській несерійці -> ігноруються
            {"id": 903, "date": "2020-06-18", "warehouse_id": None, "tovar_id": 3001, "count": -5.0, "user_id": 5, "price": 0.0, "_name": None, "f_name": None, "remark": "", "status": 3, "currency": 1, "address": "", "client_name": "ТОВ Альфа", "project_number": "", "agreement_number": ""},
            {"id": 904, "date": "2020-06-18", "warehouse_id": None, "tovar_id": 3001, "count": None, "user_id": 5, "price": 0.0, "_name": None, "f_name": None, "remark": "", "status": 3, "currency": 1, "address": "", "client_name": "ТОВ Альфа", "project_number": "", "agreement_number": ""},
        ],
    )

    rep = run_migration(session.get_bind(), snap, rates=rates)
    assert rep.contour_b_bulk_candidates == 3
    assert rep.contour_b_bulk_migrated == 3
    assert rep.contour_c_bulk_candidates == 2
    assert rep.contour_c_bulk_migrated == 2
    # 4 кабельні видачі (по 1 Product) + 1 видача на 4 сплітери (4 Product) = 8 Product
    assert rep.products_created == 8
    # 2 партії tovars.id (3001 та 3002) -> 2 ADMISSION; 3 ISSUE (1-до-1); 2 CLIENT_ISSUE (1-до-1)
    assert rep.admissions_created == 2
    assert rep.issues_created == 3
    assert rep.client_issues_created == 2

    # Картка «Сплиттер PLC1*16» не задубльована і лишилась серійною/неподільною, а видача 803 розгорнулась у 4 одиниці
    splitter_cats = session.exec(
        select(models.ProductCatalog).where(models.ProductCatalog.title == "Сплиттер PLC1*16")
    ).all()
    assert len(splitter_cats) == 1
    assert splitter_cats[0].uniq is True and splitter_cats[0].divisible is False

    splitter_prods = session.exec(
        select(models.Product).where(models.Product.id_product_catalog == splitter_cats[0].id)
    ).all()
    assert len(splitter_prods) == 4
    assert all(p.count == 1.0 and p.serial_number == "" and p.excluded_from_accounting is True for p in splitter_prods)
    assert all(ProductService().get_acquisition_cost(p.id) == 150.0 for p in splitter_prods)

    # Усі 4 розгорнуті одиниці зареєстровані в legacy_migration_map
    splitter_maps = session.exec(
        select(models.LegacyMigrationMap)
        .where(models.LegacyMigrationMap.entity_type == "unit_tf_bulk")
        .where(models.LegacyMigrationMap.legacy_key.like("803%"))
    ).all()
    assert {m.legacy_key for m in splitter_maps} == {"803", "803#1", "803#2", "803#3"}

    # Перевіряємо MovementProductsCatalog.count == 4 у документі ISSUE для сплітерів
    issues = session.exec(select(models.Issue)).all()
    splitter_issue = [
        iss for iss in issues if "Вузлова шафа №3" in (iss.movement.comment or "")
    ][0]
    assert splitter_issue.movement.products_catalog[0].count == 4

    # Перевіряємо декодування Rails-YAML !binary («Пимонов Денис») + примітку партії («Бухта Одескабель»)
    yaml_issue = [
        iss for iss in issues if "Пимонов Денис" in (iss.movement.comment or "")
    ][0]
    assert "Примітка: Пимонов Денис." in yaml_issue.movement.comment
    assert "Примітка партії: Бухта Одескабель." in yaml_issue.movement.comment

    # Порожній YAML '--- - ""' не засмічує коментар сміттям '---'
    empty_yaml_issue = [
        iss
        for iss in issues
        if iss.id not in (splitter_issue.id, yaml_issue.id)
    ][0]
    assert "---" not in (empty_yaml_issue.movement.comment or "")
    assert "Примітка партії: Бухта Одескабель." in (empty_yaml_issue.movement.comment or "")

    # Перевіряємо CLIENT_ISSUE: project_number у коментарі, contract_number не підмінений, ціна USD партій точна
    cis = session.exec(select(models.ClientIssue)).all()
    ci_proj = [ci for ci in cis if "Підключення офісу 1" in (ci.movement.comment or "")][0]
    assert ci_proj.contract_number == ""
    assert "Проєкт: 118-10." in ci_proj.movement.comment
    assert "Примітка: Підключення офісу 1." in ci_proj.movement.comment
    assert "Примітка партії: Бухта Одескабель." in ci_proj.movement.comment

    ci_dog = [ci for ci in cis if "Підключення офісу 2" in (ci.movement.comment or "")][0]
    assert ci_dog.contract_number == "ДОГ-77"
    assert "Проєкт:" not in ci_dog.movement.comment

    # Вартість USD-партій кабелю (13.40 грн/м): 20*13.4=268.0, 15*13.4=201.0, 30*13.4=402.0, 12.5*13.4=167.5 -> сума ADMISSION = 1038.5
    usd_adm = session.exec(
        select(models.Admission).where(models.Admission.dollar_rate > 0)
    ).one()
    assert usd_adm.movement.total_cost == 1038.5
    assert "Бухта Одескабель" in usd_adm.movement.comment

    # Повторний запуск — повний no-op
    rep2 = run_migration(session.get_bind(), snap, rates=rates)
    assert rep2.products_created == 0
    assert rep2.issues_created == 0
    assert rep2.client_issues_created == 0
