import reflex as rx
from sqlmodel import Session

from components.async_combobox import async_combobox
from TrifleSklad import models
from TrifleSklad.movement.products_selector.backend import ALL, ProductsSelectorState
from TrifleSklad.services.lookup_service import LookupService
from tests.conftest import make_unit


def test_lookup_product_catalog_stock_filters(session: Session, places):
    warehouse, warehouse2, _, owner, owner2 = places

    cat = models.ProductCategory(title="Патчкорди")
    session.add(cat)
    session.commit()

    p_wh1_o1 = models.ProductCatalog(
        title="Патчкорд SC/UPC - SC/UPC SM simplex 3.00 LSZH ( 3м)",
        unit="шт",
        id_category=cat.id,
    )
    p_wh1_o2 = models.ProductCatalog(
        title="Патчкорд SC/UPC - SC/UPC SM simplex 3.00 LSZH ( 5м)",
        unit="шт",
        id_category=cat.id,
    )
    p_wh2_o1 = models.ProductCatalog(
        title="Патчкорд SC/UPC - SC/UPC SM simplex 3.00 LSZH (10м)",
        unit="шт",
        id_category=cat.id,
    )
    p_deleted_only = models.ProductCatalog(
        title="Патчкорд списаний",
        unit="шт",
        id_category=cat.id,
    )
    p_zero_stock = models.ProductCatalog(
        title="Патчкорд без залишку",
        unit="шт",
        id_category=cat.id,
    )
    session.add_all([p_wh1_o1, p_wh1_o2, p_wh2_o1, p_deleted_only, p_zero_stock])
    session.commit()

    u1_a = make_unit(session, p_wh1_o1, warehouse, owner, serial="U1-A")
    u1_b = make_unit(session, p_wh1_o1, warehouse, owner, serial="U1-B")
    make_unit(session, p_wh1_o2, warehouse, owner2, serial="U2")
    make_unit(session, p_wh2_o1, warehouse2, owner, serial="U3")
    make_unit(session, p_deleted_only, warehouse, owner, serial="U-DEL", is_deleted=True)

    # Без фільтрів залишків повертається весь довідник категорії (поведінка для приходів/звітів)
    all_cat = LookupService.search_page(
        session, "product_catalog", filters={"category_id": cat.id}
    )
    assert {int(o.id) for o in all_cat.items} == {
        p_wh1_o1.id,
        p_wh1_o2.id,
        p_wh2_o1.id,
        p_deleted_only.id,
        p_zero_stock.id,
    }

    # Лише з активним залишком (будь-який склад/власник)
    in_stock = LookupService.search_page(
        session,
        "product_catalog",
        filters={"category_id": cat.id, "in_stock_only": True},
    )
    assert {int(o.id) for o in in_stock.items} == {p_wh1_o1.id, p_wh1_o2.id, p_wh2_o1.id}

    # Фільтр за складом
    by_wh1 = LookupService.search_page(
        session,
        "product_catalog",
        filters={"category_id": cat.id, "storage_id": warehouse.id},
    )
    assert {int(o.id) for o in by_wh1.items} == {p_wh1_o1.id, p_wh1_o2.id}

    # Фільтр за складом і власником
    by_wh1_o1 = LookupService.search_page(
        session,
        "product_catalog",
        filters={"category_id": cat.id, "storage_id": warehouse.id, "owner_id": owner.id},
    )
    assert [int(o.id) for o in by_wh1_o1.items] == [p_wh1_o1.id]

    # Виключення 1 з 2 одиниць — позиція ще лишається доступною
    excl_one = LookupService.search_page(
        session,
        "product_catalog",
        filters={
            "category_id": cat.id,
            "storage_id": warehouse.id,
            "owner_id": owner.id,
            "exclude_product_ids": [u1_a.id],
        },
    )
    assert [int(o.id) for o in excl_one.items] == [p_wh1_o1.id]

    # Виключення всіх одиниць позиції — позиція зникає зі списку
    excl_all = LookupService.search_page(
        session,
        "product_catalog",
        filters={
            "category_id": cat.id,
            "storage_id": warehouse.id,
            "owner_id": owner.id,
            "exclude_product_ids": [u1_a.id, u1_b.id],
        },
    )
    assert excl_all.items == []


def test_products_selector_filters_catalog_by_stock_and_resets_unavailable(
    session: Session, rx_session, places
):
    warehouse, warehouse2, _, owner, _ = places

    cat = models.ProductCategory(title="Оптика")
    session.add(cat)
    session.commit()

    p1 = models.ProductCatalog(title="Модуль SFP 1G", unit="шт", id_category=cat.id)
    p2 = models.ProductCatalog(title="Модуль SFP 10G", unit="шт", id_category=cat.id)
    p_empty = models.ProductCatalog(title="Модуль без залишку", unit="шт", id_category=cat.id)
    session.add_all([p1, p2, p_empty])
    session.commit()

    make_unit(session, p1, warehouse, owner, serial="SFP1-1")
    u2 = make_unit(session, p2, warehouse2, owner, serial="SFP10-1")

    root = rx.State(_reflex_internal_init=True)
    selector = root.get_substate(ProductsSelectorState.get_full_name().split("."))

    # Ініціалізація для warehouse + owner: у списку каталогу лише p1
    selector.set_filter(owner=owner.id, storage=warehouse.id, products=[])
    selector.lookup_open_change("filter_catalog", True)
    slot = selector.lookup_slots["filter_catalog"]
    assert [int(o.id) for o in slot.items] == [p1.id]
    assert slot.filters["storage_id"] == warehouse.id
    assert slot.filters["owner_id"] == owner.id

    # Вибір через lookup_select має повертати EventSpec, а не generator
    ev = selector.lookup_select("filter_catalog", str(p1.id), p1.title)
    assert isinstance(ev, rx.event.EventSpec)

    # Обираємо p1, потім змінюємо склад на warehouse2 (де p1 немає) — filter_catalog скидається на ALL
    selector.filter_catalog = str(p1.id)
    selector.set_filter(owner=owner.id, storage=warehouse2.id, products=[])
    assert selector.filter_catalog == ALL
    assert selector.lookup_slots["filter_catalog"].selected_id == ALL

    selector.lookup_open_change("filter_catalog", True)
    assert [int(o.id) for o in selector.lookup_slots["filter_catalog"].items] == [p2.id]

    # Обираємо p2, потім передаємо його єдину одиницю у exclude_products — filter_catalog скидається на ALL
    selector.filter_catalog = str(p2.id)
    selector.set_filter(owner=owner.id, storage=warehouse2.id, products=[u2.id])
    assert selector.filter_catalog == ALL
    selector.lookup_open_change("filter_catalog", True)
    assert selector.lookup_slots["filter_catalog"].items == []


def test_async_combobox_adaptive_width_and_tooltips():
    comp = async_combobox(ProductsSelectorState, "filter_catalog")
    rendered = str(comp)
    assert "max-content" in rendered
    assert "min(42rem, 90vw)" in rendered
    assert "var(--radix-popover-trigger-width)" in rendered
    assert "title" in rendered
