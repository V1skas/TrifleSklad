"""Автотести CLI-скрипта відновлення та перенесення раніше виданих ТМЦ
(`scripts/repair_issued_products.py`)."""

from sqlmodel import Session

from scripts.repair_issued_products import repair_issued_products
from TrifleSklad import models
from TrifleSklad.declared import MovementsStatus, MovementsType, StorageType
from tests.conftest import make_movement, make_unit


def _make_plain_non_uniq(session: Session) -> models.ProductCatalog:
    cat = models.ProductCatalog(
        title="Конектор RJ-45",
        unit="шт",
        divisible=False,
        uniq=False,
        capacity=0,
        count=0,
    )
    session.add(cat)
    session.commit()
    return cat


def test_repair_basic_issue_divisible_and_indivisible(engine, session, catalog, places):
    """Базовий кейс ISSUE: несерійні подільний і неподільний ТМЦ зі старим
    is_deleted=True на складі-джерелі після --apply відновлюються і переносяться
    на (site, owner2)."""
    cable, _ = catalog
    connector = _make_plain_non_uniq(session)
    warehouse, _, site, owner, owner2 = places

    u_div = make_unit(session, cable, warehouse, owner, count=50.0, is_deleted=True)
    u_plain = make_unit(session, connector, warehouse, owner, count=1.0, is_deleted=True)

    make_movement(
        session,
        MovementsType.ADMISSION,
        [u_div, u_plain],
        destination_storage=warehouse,
        destination_owner=owner,
        date="2026-03-01",
    )
    iss = make_movement(
        session,
        MovementsType.ISSUE,
        [u_div, u_plain],
        incoming_storage=warehouse,
        incoming_owner=owner,
        destination_storage=site,
        destination_owner=owner2,
        date="2026-03-10",
    )

    report = repair_issued_products(engine, dry_run=False)

    assert report.dry_run is False
    assert report.total_candidates == 2
    assert report.updated_total == 2
    assert report.restored_from_deleted == 2
    assert report.storage_updated == 2
    assert report.owner_updated == 2
    assert report.by_movement_type == {"ISSUE": 2, "CLIENT_ISSUE": 0}
    assert report.non_uniq_updated == 2
    assert report.uniq_updated == 0
    assert report.anomalies == []
    assert len(report.changes) == 2
    assert all(c["movement_id"] == iss.id for c in report.changes)

    session.expire_all()
    for uid in (u_div.id, u_plain.id):
        u = session.get(models.Product, uid)
        assert u.is_deleted is False
        assert u.id_storage == site.id
        assert u.id_owner == owner2.id


def test_repair_basic_client_issue(engine, session, catalog, places):
    """Базовий кейс CLIENT_ISSUE: несерійна одиниця is_deleted=True після видачі
    клієнту відновлюється і переноситься на StorageType.CLIENT і destination_owner."""
    cable, _ = catalog
    warehouse, _, _, owner, owner2 = places
    client_st = models.Storage(title="Клієнт ТОВ", type=StorageType.CLIENT)
    session.add(client_st)
    session.commit()

    unit = make_unit(session, cable, warehouse, owner, count=25.0, is_deleted=True)
    make_movement(
        session,
        MovementsType.CLIENT_ISSUE,
        [unit],
        incoming_storage=warehouse,
        incoming_owner=owner,
        destination_storage=client_st,
        destination_owner=owner2,
        date="2026-04-05",
    )

    report = repair_issued_products(engine, dry_run=False)

    assert report.updated_total == 1
    assert report.restored_from_deleted == 1
    assert report.by_movement_type == {"ISSUE": 0, "CLIENT_ISSUE": 1}
    assert report.anomalies == []

    session.expire_all()
    u = session.get(models.Product, unit.id)
    assert u.is_deleted is False
    assert u.id_storage == client_st.id
    assert u.id_owner == owner2.id


def test_repair_idempotency(engine, session, catalog, places):
    """Повторний запуск після --apply дає updated_total == 0 і already_ok == N."""
    cable, device = catalog
    warehouse, _, site, owner, owner2 = places

    u1 = make_unit(session, cable, warehouse, owner, count=40.0, is_deleted=True)
    u2 = make_unit(session, device, site, owner2, serial="SN-OK", is_deleted=False)
    make_movement(
        session,
        MovementsType.ISSUE,
        [u1, u2],
        incoming_storage=warehouse,
        incoming_owner=owner,
        destination_storage=site,
        destination_owner=owner2,
        date="2026-04-01",
    )

    first = repair_issued_products(engine, dry_run=False)
    assert first.total_candidates == 2
    assert first.updated_total == 1
    assert first.already_ok == 1

    second = repair_issued_products(engine, dry_run=False)
    assert second.total_candidates == 2
    assert second.updated_total == 0
    assert second.already_ok == 2
    assert second.changes == []
    assert second.anomalies == []


def test_repair_dry_run_does_not_modify_db(engine, session, catalog, places):
    """Режим dry_run=True формує повний звіт змін, але не змінює БД."""
    cable, _ = catalog
    warehouse, _, site, owner, owner2 = places
    unit = make_unit(session, cable, warehouse, owner, count=30.0, is_deleted=True)
    make_movement(
        session,
        MovementsType.ISSUE,
        [unit],
        incoming_storage=warehouse,
        incoming_owner=owner,
        destination_storage=site,
        destination_owner=owner2,
        date="2026-04-02",
    )

    report = repair_issued_products(engine, dry_run=True)

    assert report.dry_run is True
    assert report.updated_total == 1
    assert len(report.changes) == 1
    assert report.changes[0]["new_storage_id"] == site.id
    assert report.changes[0]["new_owner_id"] == owner2.id

    session.expire_all()
    u = session.get(models.Product, unit.id)
    assert u.is_deleted is True
    assert u.id_storage == warehouse.id
    assert u.id_owner == owner.id


def test_repair_skips_written_off_and_sold_units(engine, session, catalog, places):
    """Одиниці, що після видачі були повернуті й списані (WRITE_OFF) або продані
    (SALE), не відновлюються й лишаються is_deleted=True."""
    cable, device = catalog
    warehouse, _, site, owner, _ = places

    # Кейс 1: ISSUE -> RETURN -> WRITE_OFF
    u_wo = make_unit(session, cable, warehouse, owner, count=10.0, is_deleted=True)
    make_movement(
        session,
        MovementsType.ISSUE,
        [u_wo],
        incoming_storage=warehouse,
        incoming_owner=owner,
        destination_storage=site,
        destination_owner=owner,
        date="2026-03-01",
    )
    make_movement(
        session,
        MovementsType.RETURN,
        [u_wo],
        incoming_storage=site,
        destination_storage=warehouse,
        date="2026-03-05",
    )
    make_movement(
        session,
        MovementsType.WRITE_OFF,
        [u_wo],
        incoming_storage=warehouse,
        incoming_owner=owner,
        date="2026-03-10",
    )

    # Кейс 2: ISSUE -> RETURN -> SALE
    u_sale = make_unit(session, device, warehouse, owner, serial="SN-SOLD", is_deleted=True)
    make_movement(
        session,
        MovementsType.ISSUE,
        [u_sale],
        incoming_storage=warehouse,
        incoming_owner=owner,
        destination_storage=site,
        destination_owner=owner,
        date="2026-03-02",
    )
    make_movement(
        session,
        MovementsType.RETURN,
        [u_sale],
        incoming_storage=site,
        destination_storage=warehouse,
        date="2026-03-06",
    )
    make_movement(
        session,
        MovementsType.SALE,
        [u_sale],
        incoming_storage=warehouse,
        incoming_owner=owner,
        date="2026-03-12",
    )

    report = repair_issued_products(engine, dry_run=False)

    assert report.total_candidates == 2
    assert report.skipped_not_issued == 2
    assert report.updated_total == 0
    assert report.anomalies == []

    session.expire_all()
    assert session.get(models.Product, u_wo.id).is_deleted is True
    assert session.get(models.Product, u_sale.id).is_deleted is True


def test_repair_ignores_canceled_issue(engine, session, catalog, places):
    """Скасована видача (MovementsStatus.CANCELED) не вважається актуальною."""
    cable, _ = catalog
    warehouse, _, site, owner, owner2 = places
    unit = make_unit(session, cable, warehouse, owner, count=100.0, is_deleted=False)
    make_movement(
        session,
        MovementsType.ISSUE,
        [unit],
        incoming_storage=warehouse,
        incoming_owner=owner,
        destination_storage=site,
        destination_owner=owner2,
        date="2026-03-15",
        status=MovementsStatus.CANCELED,
    )

    report = repair_issued_products(engine, dry_run=False)

    assert report.total_candidates == 0
    assert report.updated_total == 0

    session.expire_all()
    u = session.get(models.Product, unit.id)
    assert u.is_deleted is False
    assert (u.id_storage, u.id_owner) == (warehouse.id, owner.id)


def test_repair_chain_of_multiple_issues_uses_latest(engine, session, catalog, places):
    """Ланцюжок ISSUE #1 -> RETURN -> ISSUE #2 переносить одиницю за останнім
    актуальним документом (site2, owner2)."""
    cable, _ = catalog
    warehouse, _, site1, owner1, owner2 = places
    site2 = models.Storage(title="Площадка 2", type=StorageType.TECHNICAL_SITE)
    session.add(site2)
    session.commit()

    unit = make_unit(session, cable, warehouse, owner1, count=60.0, is_deleted=True)
    make_movement(
        session,
        MovementsType.ISSUE,
        [unit],
        incoming_storage=warehouse,
        incoming_owner=owner1,
        destination_storage=site1,
        destination_owner=owner1,
        date="2026-03-01",
    )
    make_movement(
        session,
        MovementsType.RETURN,
        [unit],
        incoming_storage=site1,
        destination_storage=warehouse,
        date="2026-03-05",
    )
    iss2 = make_movement(
        session,
        MovementsType.ISSUE,
        [unit],
        incoming_storage=warehouse,
        incoming_owner=owner1,
        destination_storage=site2,
        destination_owner=owner2,
        date="2026-03-10",
    )

    report = repair_issued_products(engine, dry_run=False)

    assert report.updated_total == 1
    assert report.changes[0]["movement_id"] == iss2.id
    assert report.anomalies == []

    session.expire_all()
    u = session.get(models.Product, unit.id)
    assert u.is_deleted is False
    assert (u.id_storage, u.id_owner) == (site2.id, owner2.id)


def test_repair_anomalies_safety_guards(engine, session, catalog, places):
    """Safety guards: видалений Storage, видалений Owner та backdated WRITE_OFF
    із id > issue.id не оновлюються й фіксуються в report.anomalies."""
    cable, _ = catalog
    warehouse, _, site, owner, owner2 = places

    deleted_site = models.Storage(
        title="Видалена площадка", type=StorageType.TECHNICAL_SITE, is_deleted=True
    )
    deleted_owner = models.Owner(title="Видалений власник", is_deleted=True)
    session.add_all([deleted_site, deleted_owner])
    session.commit()

    # 1. Цільовий Storage видалено
    u_del_st = make_unit(session, cable, warehouse, owner, count=10.0, is_deleted=True)
    make_movement(
        session,
        MovementsType.ISSUE,
        [u_del_st],
        incoming_storage=warehouse,
        incoming_owner=owner,
        destination_storage=deleted_site,
        destination_owner=owner,
        date="2026-03-10",
    )

    # 2. Цільовий Owner видалено
    u_del_own = make_unit(session, cable, warehouse, owner, count=20.0, is_deleted=True)
    make_movement(
        session,
        MovementsType.ISSUE,
        [u_del_own],
        incoming_storage=warehouse,
        incoming_owner=owner,
        destination_storage=site,
        destination_owner=deleted_owner,
        date="2026-03-10",
    )

    # 3. Backdated WRITE_OFF: дата раніше за ISSUE, але id > issue.id
    u_backdated = make_unit(session, cable, warehouse, owner, count=30.0, is_deleted=True)
    iss_bd = make_movement(
        session,
        MovementsType.ISSUE,
        [u_backdated],
        incoming_storage=warehouse,
        incoming_owner=owner,
        destination_storage=site,
        destination_owner=owner2,
        date="2026-03-20",
    )
    wo_bd = make_movement(
        session,
        MovementsType.WRITE_OFF,
        [u_backdated],
        incoming_storage=warehouse,
        incoming_owner=owner,
        date="2026-03-15",
    )
    assert wo_bd.id > iss_bd.id

    report = repair_issued_products(engine, dry_run=False)

    assert report.total_candidates == 3
    assert report.updated_total == 0
    assert len(report.anomalies) == 3

    reasons_by_pid = {a["product_id"]: a["reason"] for a in report.anomalies}
    assert reasons_by_pid[u_del_st.id] == "missing_or_deleted_storage"
    assert reasons_by_pid[u_del_own.id] == "missing_or_deleted_owner"
    assert reasons_by_pid[u_backdated.id] == "backdated_write_off_or_sale_after_issue"

    session.expire_all()
    for uid in (u_del_st.id, u_del_own.id, u_backdated.id):
        u = session.get(models.Product, uid)
        assert u.is_deleted is True
        assert (u.id_storage, u.id_owner) == (warehouse.id, owner.id)


def test_repair_only_non_uniq_flag(engine, session, catalog, places):
    """Прапорець only_non_uniq=True пропускає розсинхронізовані uniq=True одиниці
    та виправляє лише uniq=False."""
    cable, device = catalog
    warehouse, _, site, owner, owner2 = places

    u_non_uniq = make_unit(session, cable, warehouse, owner, count=15.0, is_deleted=True)
    # Штучно розсинхронізований серійний товар (не переїхав на site)
    u_uniq = make_unit(
        session, device, warehouse, owner, serial="SN-DESYNC", is_deleted=True
    )
    make_movement(
        session,
        MovementsType.ISSUE,
        [u_non_uniq, u_uniq],
        incoming_storage=warehouse,
        incoming_owner=owner,
        destination_storage=site,
        destination_owner=owner2,
        date="2026-04-10",
    )

    report_filtered = repair_issued_products(engine, dry_run=False, only_non_uniq=True)
    assert report_filtered.updated_total == 1
    assert report_filtered.non_uniq_updated == 1
    assert report_filtered.uniq_updated == 0
    assert report_filtered.skipped_uniq == 1

    session.expire_all()
    assert session.get(models.Product, u_non_uniq.id).is_deleted is False
    assert session.get(models.Product, u_non_uniq.id).id_storage == site.id
    # Серійна залишилась незміненою
    assert session.get(models.Product, u_uniq.id).is_deleted is True
    assert session.get(models.Product, u_uniq.id).id_storage == warehouse.id

    # Без прапорця only_non_uniq серійна також виправляється й підсвічується у звіті
    report_all = repair_issued_products(engine, dry_run=False, only_non_uniq=False)
    assert report_all.already_ok == 1
    assert report_all.updated_total == 1
    assert report_all.uniq_updated == 1
    assert report_all.non_uniq_updated == 0

    session.expire_all()
    u_uniq_db = session.get(models.Product, u_uniq.id)
    assert u_uniq_db.is_deleted is False
    assert (u_uniq_db.id_storage, u_uniq_db.id_owner) == (site.id, owner2.id)
