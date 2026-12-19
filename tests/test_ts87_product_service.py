"""TS-87: тести ProductService — поділ, фільтри products_selector, масовий вибір
та читання видалених одиниць із зв'язками."""

import pytest

from TrifleSklad import models
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.product import ProductService
from tests.conftest import make_unit


def test_split_product_and_invalid_amount(rx_session, session, catalog, places):
    cable, _ = catalog
    warehouse, _, _, owner, _ = places
    parent = make_unit(session, cable, warehouse, owner, count=100)

    psvc = ProductService()
    child = psvc.split_product(parent.id, 30)

    assert child.id is not None
    assert child.id != parent.id
    assert child.id_parent == parent.id
    assert child.count == 30
    assert child.id_storage == warehouse.id
    assert child.id_owner == owner.id

    session.expire_all()
    assert session.get(models.Product, parent.id).count == 70

    # Неприпустима кількість для поділу -> ServiceError без зміни залишку
    with pytest.raises(ServiceError):
        psvc.split_product(parent.id, 70)
    with pytest.raises(ServiceError):
        psvc.split_product(parent.id, 0)
    session.expire_all()
    assert session.get(models.Product, parent.id).count == 70


def test_selector_filters_mass_select_and_totals(rx_session, session, catalog, places):
    cable, device = catalog
    warehouse, _, site, owner, owner2 = places

    cat_a = models.ProductCategory(title="Категорія А")
    session.add(cat_a)
    session.commit()
    cable.id_category = cat_a.id
    session.add(cable)

    no_fixed = models.ProductCatalog(
        title="Рідина",
        unit="каністр",
        capacity_unit="л",
        divisible=True,
        uniq=False,
        capacity=0,
        no_fixed_capacity=True,
        id_category=cat_a.id,
    )
    session.add(no_fixed)
    session.commit()

    full_drum = make_unit(session, cable, warehouse, owner, count=100)
    part_drum = make_unit(session, cable, warehouse, owner, count=40)
    excl_dev = make_unit(session, device, warehouse, owner, serial="EXCL-1")
    excl_dev.excluded_from_accounting = True
    session.add(excl_dev)
    nf_unit = make_unit(session, no_fixed, warehouse, owner, count=1.5)
    other_owner_unit = make_unit(session, device, site, owner2, serial="SITE-O2")
    other_owner_unit2 = make_unit(session, device, site, owner, serial="SITE-O1")
    session.commit()

    psvc = ProductService()

    # owner_id == -1 (режим повернення) не фільтрує за власником
    site_units, has_more = psvc.get_filtered_paginated_by_owner_storage(
        owner_id=-1, storage_id=site.id, exclude_ids=[]
    )
    assert not has_more
    assert {u.id for u in site_units} == {other_owner_unit.id, other_owner_unit2.id}

    # exclude_ids, category_id, accounting
    inc_units, _ = psvc.get_filtered_paginated_by_owner_storage(
        owner_id=owner.id,
        storage_id=warehouse.id,
        exclude_ids=[full_drum.id],
        accounting="included",
    )
    assert {u.id for u in inc_units} == {part_drum.id, nf_unit.id}

    exc_units, _ = psvc.get_filtered_paginated_by_owner_storage(
        owner_id=owner.id,
        storage_id=warehouse.id,
        exclude_ids=[],
        accounting="excluded",
    )
    assert [u.id for u in exc_units] == [excl_dev.id]

    # Масовий вибір: повнота для фіксованої ємності vs no_fixed_capacity
    full_only = psvc.get_units_for_mass_select(
        owner_id=owner.id,
        storage_id=warehouse.id,
        catalog_id=cable.id,
        exclude_ids=[],
        full_only=True,
        capacity=100,
        limit=10,
        no_fixed=False,
    )
    assert [u.id for u in full_only] == [full_drum.id]

    nf_mass = psvc.get_units_for_mass_select(
        owner_id=owner.id,
        storage_id=warehouse.id,
        catalog_id=no_fixed.id,
        exclude_ids=[],
        full_only=True,
        capacity=0,
        limit=10,
        no_fixed=True,
    )
    assert [u.id for u in nf_mass] == [nf_unit.id]

    # Підбір за мірою + залишки
    measure_units = psvc.get_units_for_measure(
        owner_id=owner.id, storage_id=warehouse.id, catalog_id=cable.id, exclude_ids=[]
    )
    assert {u.id for u in measure_units} == {full_drum.id, part_drum.id}

    totals = psvc.get_stock_totals_by_owner_storage(
        owner_id=owner.id, storage_id=warehouse.id, catalog_id=cable.id, exclude_ids=[]
    )
    assert totals[0] == 2
    assert totals[1] == 140

    # Категорії та позиції каталогу в наявності
    cats = psvc.get_categories_by_owner_storage(owner.id, warehouse.id)
    assert any(cid == cat_a.id for cid, _ in cats)
    opts = psvc.get_catalog_options_by_owner_storage(
        owner.id, warehouse.id, category_id=cat_a.id
    )
    assert {cid for cid, _ in opts} == {cable.id, no_fixed.id}


def test_get_by_id_with_relationships_includes_deleted_unit(
    rx_session, session, catalog, places
):
    _, device = catalog
    warehouse, _, _, owner, _ = places
    unit = make_unit(session, device, warehouse, owner, serial="DEL-SN", is_deleted=True)

    loaded = ProductService().get_by_id_with_relationships(unit.id)
    assert loaded is not None
    assert loaded.is_deleted is True
    assert loaded.serial_number == "DEL-SN"
    assert loaded.product_catalog.title == "Роутер"
    assert loaded.storage.title == "Склад №1"
    assert loaded.owner.title == "Власник"
