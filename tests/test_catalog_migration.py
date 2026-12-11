"""Комплексні тести міграції розділу «Каталог» на новий UI/сервісний шар."""

import pytest

from TrifleSklad import models
from TrifleSklad.actions import Action
from TrifleSklad.declared import MovementsStatus, MovementsType, RequestStatus, StorageType
from TrifleSklad.services.catalog_hub import CatalogHubService
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.nds_rate import NdsRateService
from TrifleSklad.services.owner import OwnerService
from TrifleSklad.services.payment_type import PaymentTypeService
from TrifleSklad.services.product_catalog import ProductCatalogService
from TrifleSklad.services.product_category import ProductCategoryService
from TrifleSklad.services.storage import StorageService
from TrifleSklad.services.supplier import SupplierService
from tests.conftest import make_movement, make_unit


def test_category_tree_counts_breadcrumbs_and_can_delete(session, rx_session):
    cat_svc = ProductCategoryService()
    prod_svc = ProductCatalogService()

    root = cat_svc.add_one(models.ProductCategory(title="Мережеве"), "admin")
    lvl1 = cat_svc.add_one(models.ProductCategory(title="Комутатори", id_parent=root.id), "admin")
    lvl2 = cat_svc.add_one(models.ProductCategory(title="L3", id_parent=lvl1.id), "admin")
    empty_cat = cat_svc.add_one(models.ProductCategory(title="Порожня"), "admin")

    prod_svc.add_one(
        models.ProductCatalog(title="Switch-24", unit="шт", id_category=lvl2.id),
        "admin",
    )
    deleted_prod = prod_svc.add_one(
        models.ProductCatalog(title="OldSwitch", unit="шт", id_category=lvl1.id),
        "admin",
    )
    prod_svc.delete_one(deleted_prod.id, "admin")

    nodes = {n.id: n for n in cat_svc.get_tree_with_counts()}
    assert nodes[root.id].depth == 0
    assert nodes[root.id].has_children is True
    assert nodes[root.id].direct_products_count == 0
    assert nodes[root.id].subtree_products_count == 1
    assert nodes[lvl1.id].direct_products_count == 0
    assert nodes[lvl1.id].subtree_products_count == 1
    assert nodes[lvl2.id].direct_products_count == 1
    assert nodes[lvl2.id].full_path == "Мережеве / Комутатори / L3"

    breadcrumbs = cat_svc.get_breadcrumb_nodes(lvl2.id)
    assert breadcrumbs == [
        (str(root.id), "Мережеве"),
        (str(lvl1.id), "Комутатори"),
        (str(lvl2.id), "L3"),
    ]

    ok_root, reason_root = cat_svc.can_delete(root.id)
    assert ok_root is False
    assert "підкатегорій" in reason_root

    ok_leaf, reason_leaf = cat_svc.can_delete(lvl2.id)
    assert ok_leaf is False
    assert "позицій ТМЦ" in reason_leaf

    ok_empty, _ = cat_svc.can_delete(empty_cat.id)
    assert ok_empty is True
    assert cat_svc.delete_one(empty_cat.id, "admin") is True


def test_product_catalog_stats_chips_search_and_units_mode(session, rx_session, places):
    warehouse, warehouse2, _site, owner, _owner2 = places
    cat_svc = ProductCategoryService()
    prod_svc = ProductCatalogService()

    root = cat_svc.add_one(models.ProductCategory(title="Кабель"), "admin")
    sub = cat_svc.add_one(models.ProductCategory(title="Оптичний", id_parent=root.id), "admin")
    net = cat_svc.add_one(models.ProductCategory(title="Активне"), "admin")

    cable = prod_svc.add_one(
        models.ProductCatalog(
            title="ОКП-12",
            unit="бух",
            capacity_unit="м",
            id_category=sub.id,
            divisible=True,
            capacity=100.0,
        ),
        "admin",
    )
    bulk = prod_svc.add_one(
        models.ProductCatalog(
            title="Гофра",
            unit="бух",
            capacity_unit="м",
            id_category=sub.id,
            divisible=True,
            no_fixed_capacity=True,
            capacity=0.0,
        ),
        "admin",
    )
    router = prod_svc.add_one(
        models.ProductCatalog(
            title="ONU-1G",
            unit="шт",
            id_category=net.id,
            uniq=True,
            capacity=1.0,
        ),
        "admin",
    )
    zero_item = prod_svc.add_one(
        models.ProductCatalog(title="Патчкорд", unit="шт", id_category=net.id),
        "admin",
    )

    u_cable1 = make_unit(session, cable, warehouse, owner, count=100.0)
    u_cable2 = make_unit(session, cable, warehouse2, owner, count=50.0)
    u_cable_del = make_unit(session, cable, warehouse, owner, count=100.0, is_deleted=True)
    assert u_cable_del.is_deleted is True

    make_unit(session, bulk, warehouse, owner, count=12.5)
    u_router = make_unit(session, router, warehouse, owner, count=1.0, serial="SN-ONU-777")
    u_router.excluded_from_accounting = True
    session.add(u_router)
    session.commit()

    make_movement(
        session,
        MovementsType.MOVEMENT,
        [u_cable1, u_cable2],
        incoming_storage=warehouse,
        incoming_owner=owner,
        destination_storage=warehouse2,
        destination_owner=owner,
    )

    # Пошук за гілкою кореня категорії "Кабель" знаходить обидва підкатегорійні товари
    total, _pages, rows = prod_svc.get_page_with_stats(
        page=1, limit=20, category_id=str(root.id)
    )
    assert total == 2
    by_id = {r.id: r for r in rows}
    assert by_id[cable.id].total_stock == pytest.approx(150.0)
    assert by_id[cable.id].total_stock_label == "150 м"
    assert by_id[cable.id].units_count_label == "1.5 (2)"
    assert by_id[cable.id].storages_count == 2
    assert by_id[bulk.id].capacity_label == "∞"
    assert by_id[bulk.id].total_stock_label == "12.5 м"

    # Пошук за серійним номером одиниці і назвою об'єкта
    _, _, sn_rows = prod_svc.get_page_with_stats(page=1, limit=20, search_str="onu-777")
    assert [r.id for r in sn_rows] == [router.id]
    _, _, st_rows = prod_svc.get_page_with_stats(page=1, limit=20, search_str="Склад №2")
    assert [r.id for r in st_rows] == [cable.id]

    # Фільтр-чіпи
    _, _, zero_rows = prod_svc.get_page_with_stats(page=1, limit=20, chip_filter="zero")
    assert [r.id for r in zero_rows] == [zero_item.id]
    _, _, excl_rows = prod_svc.get_page_with_stats(page=1, limit=20, chip_filter="excluded")
    assert [r.id for r in excl_rows] == [router.id]
    _, _, uniq_rows = prod_svc.get_page_with_stats(page=1, limit=20, chip_filter="uniq")
    assert [r.id for r in uniq_rows] == [router.id]

    # Режим «Одиниці та SN»
    u_total, _u_pages, u_rows = prod_svc.get_units_page_by_branch(
        chip_filter="excluded", page=1, limit=20
    )
    assert u_total == 1
    assert u_rows[0].serial_number == "SN-ONU-777"
    assert u_rows[0].excluded_from_accounting is True

    # Деталізація для Drawer / 360°
    breakdown = prod_svc.get_storage_breakdown(cable.id)
    assert len(breakdown) == 2

    units_p1, has_more = prod_svc.get_units_for_catalog(cable.id, limit=1, offset=0)
    assert len(units_p1) == 1
    assert has_more is True

    movements = prod_svc.get_recent_movements(cable.id, limit=10)
    assert len(movements) == 1


def test_product_catalog_can_delete_blocks_units_and_open_requests(session, rx_session, places):
    warehouse, _w2, _site, owner, _o2 = places
    cat_svc = ProductCategoryService()
    prod_svc = ProductCatalogService()

    cat = cat_svc.add_one(models.ProductCategory(title="Інструмент"), "admin")
    prod = prod_svc.add_one(models.ProductCatalog(title="Крімпер", unit="шт", id_category=cat.id), "admin")
    unit = make_unit(session, prod, warehouse, owner, count=1.0)

    # 1. Блокування через активну одиницю
    ok1, reason1 = prod_svc.can_delete(prod.id)
    assert ok1 is False
    assert "активних одиниць" in reason1
    with pytest.raises(ServiceError):
        prod_svc.delete_one(prod.id, "admin")

    # 2. Списуємо одиницю, але створюємо відкриту заявку
    unit.is_deleted = True
    session.add(unit)
    req = models.Request(
        type=MovementsType.ISSUE,
        id_author="admin",
        date="2026-12-01",
        status=RequestStatus.NEW,
    )
    session.add(req)
    session.flush()
    session.add(
        models.RequestProductsCatalog(
            id_request=req.id,
            id_product_catalog=prod.id,
            count=1,
        )
    )
    session.commit()

    ok2, reason2 = prod_svc.can_delete(prod.id)
    assert ok2 is False
    assert "відкритих заявок" in reason2

    # 3. Заявка виконана — тепер видалення дозволене
    req.status = RequestStatus.COMPLETED
    session.add(req)
    session.commit()

    ok3, _ = prod_svc.can_delete(prod.id)
    assert ok3 is True
    assert prod_svc.delete_one(prod.id, "admin") is True


def test_storage_and_client_pages_devices_and_can_delete(session, rx_session, catalog):
    cable, device = catalog
    worker = models.Worker(fio="Іваненко Іван")
    owner = models.Owner(title="ТОВ Трайфл")
    session.add_all([worker, owner])
    session.commit()

    st_svc = StorageService()
    wh = st_svc.add_one(
        models.Storage(
            type=StorageType.WAREHOUSE,
            title="Головний склад",
            address="вул. Центральна 1",
            id_responsible=worker.id,
            is_default=True,
        ),
        "admin",
    )
    site = st_svc.add_one(
        models.Storage(
            type=StorageType.TECHNICAL_SITE,
            title="Вузол Північ",
            address="пр. Миру 10",
            id_responsible=worker.id,
        ),
        "admin",
    )
    client = st_svc.add_one(
        models.Storage(
            type=StorageType.CLIENT,
            title="ФОП Коваленко",
            address="вул. Садова 5",
            id_responsible=worker.id,
        ),
        "admin",
    )

    u_wh = make_unit(session, cable, wh, owner, count=50.0)
    u_cl = make_unit(session, device, client, owner, count=1.0, serial="SN-CL-10")

    # Дві видачі клієнту: активна і пізніша скасована (має ігноруватись!)
    m_active = make_movement(
        session,
        MovementsType.CLIENT_ISSUE,
        [u_cl],
        incoming_storage=wh,
        incoming_owner=owner,
        destination_storage=client,
        destination_owner=owner,
        date="2026-11-20",
        status=MovementsStatus.CLOSED,
    )
    session.add(
        models.ClientIssue(
            id=m_active.id,
            id_recipient=worker.id,
            contract_number="ДГ-2026/100",
            installation_address="офіс 12",
        )
    )
    m_canceled = make_movement(
        session,
        MovementsType.CLIENT_ISSUE,
        [u_cl],
        incoming_storage=wh,
        incoming_owner=owner,
        destination_storage=client,
        destination_owner=owner,
        date="2026-11-25",
        status=MovementsStatus.CANCELED,
    )
    session.add(
        models.ClientIssue(
            id=m_canceled.id,
            id_recipient=worker.id,
            contract_number="ДГ-CANCEL",
            installation_address="помилковий",
        )
    )
    session.commit()

    # Перевірка сторінки об'єктів
    tot_st, _, st_rows = st_svc.get_storage_page(
        type_in=[StorageType.WAREHOUSE, StorageType.TECHNICAL_SITE, StorageType.DEPARTMENT],
        chip_filter="default",
    )
    assert tot_st == 1
    assert st_rows[0].id == wh.id
    assert st_rows[0].units_count == 1
    assert st_rows[0].responsible_fio == "Іваненко Іван"

    # Перевірка сторінки клієнтів і пошуку за номером договору
    tot_cl, _, cl_rows = st_svc.get_client_page(search_str="2026/100")
    assert tot_cl == 1
    assert cl_rows[0].contract_number == "ДГ-2026/100"
    assert cl_rows[0].units_count == 1

    # Пристрої клієнта з прив'язкою договору
    devices, has_more = st_svc.get_client_devices(client.id)
    assert has_more is False
    assert len(devices) == 1
    assert devices[0].contract_number == "ДГ-2026/100"
    assert devices[0].installation_address == "офіс 12"

    # Блокування видалення: за замовчуванням + активна одиниця
    ok_wh, reason_wh = st_svc.can_delete(wh.id)
    assert ok_wh is False
    assert "за замовчуванням" in reason_wh
    assert "активних одиниць" in reason_wh

    # Порожню техплощадку можна видалити, якщо немає відкритих заявок
    assert u_wh.id > 0
    ok_site, _ = st_svc.can_delete(site.id)
    assert ok_site is True
    assert st_svc.delete_one(site.id, "admin") is True


def test_supplier_owner_and_lookups_stats_and_can_delete(session, rx_session, catalog, places):
    cable, _device = catalog
    warehouse, _w2, _site, owner, _o2 = places
    sup_svc = SupplierService()
    own_svc = OwnerService()
    pt_svc = PaymentTypeService()
    nds_svc = NdsRateService()

    sup = sup_svc.add_one(models.Supplier(title="Альфа-Трейд", edrpou="12345678"), "admin")
    pt = pt_svc.add_one(models.PaymentType(title="Готівка", is_default=True), "admin")
    nds = nds_svc.add_one(models.NDSRate(title="ПДВ 20%", rate=20.0, is_default=False), "admin")

    u1 = make_unit(session, cable, warehouse, owner, count=10.0)
    u1.excluded_from_accounting = True
    session.add(u1)
    session.commit()

    # Активне постачання + скасоване постачання
    m_ok = make_movement(
        session,
        MovementsType.ADMISSION,
        [u1],
        destination_storage=warehouse,
        destination_owner=owner,
        date="2026-11-10",
        status=MovementsStatus.CLOSED,
    )
    m_ok.total_cost = 1500.0
    session.add(m_ok)
    session.add(
        models.Admission(
            id=m_ok.id,
            id_payment_type=pt.id,
            id_supplier=sup.id,
            id_nds_rate=nds.id,
            invoice_number="INV-1",
        )
    )

    m_cancel = make_movement(
        session,
        MovementsType.ADMISSION,
        [u1],
        destination_storage=warehouse,
        destination_owner=owner,
        date="2026-11-15",
        status=MovementsStatus.CANCELED,
    )
    m_cancel.total_cost = 9999.0
    session.add(m_cancel)
    session.add(
        models.Admission(
            id=m_cancel.id,
            id_payment_type=pt.id,
            id_supplier=sup.id,
            id_nds_rate=nds.id,
            invoice_number="INV-CANCELED",
        )
    )
    session.commit()

    # Постачальник: сума та кількість лише по нескасованим
    tot_sup, _, sup_rows = sup_svc.get_page_with_stats(search_str="12345678")
    assert tot_sup == 1
    assert sup_rows[0].admissions_count == 1
    assert sup_rows[0].total_sum == pytest.approx(1500.0)

    adms = sup_svc.get_supplier_admissions(sup.id)
    assert len(adms) == 2

    # Блокування видалення постачальника, типу оплати (default + admission), ставки ПДВ (admission), власника (unit)
    assert sup_svc.can_delete(sup.id)[0] is False
    assert pt_svc.can_delete(pt.id)[0] is False
    assert nds_svc.can_delete(nds.id)[0] is False
    assert own_svc.can_delete(owner.id)[0] is False

    # Статистика власника і перелік довідників
    _, _, own_rows = own_svc.get_page_with_stats(chip_filter="excluded")
    assert len(own_rows) == 1
    assert own_rows[0].excluded_count == 1

    pt_rows = {r.id: r for r in pt_svc.get_list_items()}
    assert pt.id in pt_rows
    nds_rows = {r.id: r for r in nds_svc.get_list_items()}
    assert nds.id in nds_rows

    # Після скасування активного постачання постачальник і ставка ПДВ розблоковуються
    m_ok.status = MovementsStatus.CANCELED
    session.add(m_ok)
    session.commit()

    assert sup_svc.can_delete(sup.id)[0] is True
    assert nds_svc.can_delete(nds.id)[0] is True
    assert nds_svc.delete_one(nds.id, "admin") is True
    # А тип оплати із is_default=True все одно захищений
    assert pt_svc.can_delete(pt.id)[0] is False


def test_catalog_hub_rbac_filtering_and_attention(session, rx_session, places):
    warehouse, _w2, _site, owner, _o2 = places
    cat = ProductCategoryService().add_one(models.ProductCategory(title="Різне"), "admin")
    p_zero = ProductCatalogService().add_one(
        models.ProductCatalog(title="Нульова позиція", unit="шт", id_category=cat.id),
        "admin",
    )
    p_live = ProductCatalogService().add_one(
        models.ProductCatalog(title="Активна позиція", unit="шт", id_category=cat.id),
        "admin",
    )
    u = make_unit(session, p_live, warehouse, owner, count=1.0, serial="SN-HUB-01")
    u.excluded_from_accounting = True
    session.add(u)
    SupplierService().add_one(models.Supplier(title="Постачальник Хаб", edrpou="88887777"), "admin")
    session.commit()

    hub = CatalogHubService()

    # Урізані права: лише перегляд постачальників
    limited = {str(Action.SUPPLIERS_LIST)}
    counts_limited = hub.get_overview_counts(limited)
    assert set(counts_limited.keys()) == {"suppliers"}
    zero_lim, zero_tot_lim = hub.get_attention_summary(limited)
    assert zero_lim == [] and zero_tot_lim == 0
    hits_lim = hub.global_search("SN-HUB-01", limited)
    assert hits_lim == []

    # Повні права
    full = {
        str(Action.PRODUCTS_LIST),
        str(Action.CATEGORIES_LIST),
        str(Action.SUPPLIERS_LIST),
        str(Action.STORAGE_LIST),
        str(Action.REPORTS_UNITS),
    }
    zero_full, zero_tot_full = hub.get_attention_summary(full)
    assert zero_tot_full == 1
    assert zero_full[0].id == p_zero.id

    hits_sn = hub.global_search("SN-HUB-01", full)
    assert len(hits_sn) == 1
    assert hits_sn[0].key == "products"
    assert any("Одиниця" == h.badge for h in hits_sn[0].hits)


def test_sidebar_tree_collapse_filtering():
    import reflex as rx

    from TrifleSklad.services.catalog_dto import CategoryTreeNode
    from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

    root = rx.State(_reflex_internal_init=True)
    state = root.get_substate(CatalogSidebarState.get_full_name().split("."))
    state.category_nodes = [
        CategoryTreeNode(id=1, id_str="1", title="Мережеве", depth=0, has_children=True),
        CategoryTreeNode(id=2, id_str="2", id_parent=1, title="Комутатори", depth=1, has_children=True),
        CategoryTreeNode(id=3, id_str="3", id_parent=2, title="L3", depth=2, has_children=False),
        CategoryTreeNode(id=4, id_str="4", title="Сервери", depth=0, has_children=False),
    ]

    assert [n.id for n in state.visible_category_nodes] == [1, 2, 3, 4]

    state.toggle_category_collapse(1)
    assert [n.id for n in state.visible_category_nodes] == [1, 4]

    # Повторний клік розгортає гілку назад разом із вкладеним піддеревом
    state.toggle_category_collapse(1)
    assert [n.id for n in state.visible_category_nodes] == [1, 2, 3, 4]

    # Згортання лише середнього рівня ховає лише L3
    state.toggle_category_collapse(2)
    assert [n.id for n in state.visible_category_nodes] == [1, 2, 4]


def test_inspector_return_flag_and_sort_toggling(monkeypatch):
    import reflex as rx

    from TrifleSklad.states.owner import ListOwnerState

    root = rx.State(_reflex_internal_init=True)
    state = root.get_substate(ListOwnerState.get_full_name().split("."))
    state._keep_drawer_on_return = True

    assert state._consume_return_flag() is True
    assert state._keep_drawer_on_return is False
    # Повторний виклик у межах 0.8 с (on_load + on_mount у Reflex) також зберігає контекст
    assert state._consume_return_flag() is True

    # Після завершення 0.8-секундного вікна прапор більше не спрацьовує
    state._return_restored_at = state._return_restored_at - 1.5
    assert state._consume_return_flag() is False

    # Серверне перемикання мульти-сортування без звернення до БД (перехоплюємо метод класу)
    monkeypatch.setattr(ListOwnerState, "_reload_list", lambda self: None)
    state.toggle_sort("title")
    assert list(state.sort_specs) == [("title", "desc")]
    state.toggle_sort("units_count")
    assert list(state.sort_specs) == [("title", "desc"), ("units_count", "asc")]


def test_inspector_sanitize_history_detail_rbac():
    import reflex as rx

    from TrifleSklad.states.app import AppState
    from TrifleSklad.states.owner import ListOwnerState

    root = rx.State(_reflex_internal_init=True)
    app = root.get_substate(AppState.get_full_name().split("."))
    app.auth_token = models.AuthToken(token="tok-rbac", id_user="tester")
    state = root.get_substate(ListOwnerState.get_full_name().split("."))
    sample_entries = [
        (10, "2026-12-01 12:00", "admin", "update", "Назва", [("title", "A", "B")], "корекція"),
    ]

    # Є право перегляду історії, але без DETAIL — список змінених полів порожній
    app.user_actions = [str(Action.OWNERS_HISTORY)]
    sanitized = state._sanitize_history_entries(sample_entries)
    assert len(sanitized) == 1
    assert sanitized[0][4] == "Назва"
    assert sanitized[0][5] == []
    assert sanitized[0][6] == "корекція"

    # З правом OWNERS_HISTORY_DETAIL деталі полів зберігаються
    app.user_actions = [str(Action.OWNERS_HISTORY), str(Action.OWNERS_HISTORY_DETAIL)]
    full_entries = state._sanitize_history_entries(sample_entries)
    assert full_entries[0][5] == [("title", "A", "B")]


@pytest.mark.anyio
async def test_category_and_lookup_redirect_targets():
    import reflex as rx

    from TrifleSklad import routes
    from TrifleSklad.states.app import AppState
    from TrifleSklad.states.catalog_sidebar import CatalogSidebarState
    from TrifleSklad.states.category import (
        EditCategoriesState,
        ListCategoriesState,
        ViewCategoriesState,
    )
    from TrifleSklad.states.nds_rate import AddNdsRateState, EditNdsRateState, ViewNdsRateState
    from TrifleSklad.states.payment_type import (
        AddPaymentTypeState,
        EditPaymentTypeState,
        ViewPaymentTypeState,
    )

    root = rx.State(_reflex_internal_init=True)
    app = root.get_substate(AppState.get_full_name().split("."))
    app.auth_token = models.AuthToken(token="tok-redir", id_user="tester")
    app.user = models.User(login="tester", id_worker=1, salt="s", password_hash="h")
    sidebar = root.get_substate(CatalogSidebarState.get_full_name().split("."))

    def _redirect_path(event_spec) -> str:
        ev = event_spec[0] if isinstance(event_spec, list) else event_spec
        for k, v in ev.args:
            if getattr(k, "_js_expr", str(k)) == "path":
                return str(getattr(v, "_var_value", getattr(v, "_js_expr", ""))).strip('"')
        return ""

    app.user_actions = [str(Action.CATEGORIES_LIST)]
    cat_list = root.get_substate(ListCategoriesState.get_full_name().split("."))
    ev_cat_list = await cat_list.on_load()
    assert _redirect_path(ev_cat_list) == routes.CATALOG_PRODUCTS
    assert sidebar.active_category_id == "all"
    assert sidebar.catalog_tree_open is False

    app.user_actions = [str(Action.CATEGORIES_EDIT)]
    cat_edit = root.get_substate(EditCategoriesState.get_full_name().split("."))
    ev_cat_edit = await cat_edit.on_load("17")
    assert _redirect_path(ev_cat_edit) == f"{routes.CATALOG_PRODUCTS}?cat=17"
    assert sidebar.active_category_id == "17"
    assert sidebar.catalog_tree_open is False

    app.user_actions = [str(Action.CATEGORIES_VIEW)]
    cat_view = root.get_substate(ViewCategoriesState.get_full_name().split("."))
    ev_cat_view = await cat_view.on_load("42")
    assert _redirect_path(ev_cat_view) == f"{routes.CATALOG_PRODUCTS}?cat=42"
    assert sidebar.catalog_tree_open is False

    for cls, perm in (
        (AddPaymentTypeState, Action.PAYMENT_TYPE_CREATE),
        (EditPaymentTypeState, Action.PAYMENT_TYPE_EDIT),
        (ViewPaymentTypeState, Action.PAYMENT_TYPE_VIEW),
    ):
        app.user_actions = [str(perm)]
        st = root.get_substate(cls.get_full_name().split("."))
        ev = st.on_load() if cls is AddPaymentTypeState else st.on_load("5")
        assert _redirect_path(ev) == routes.CATALOG_PAYMENT_TYPES

    for cls, perm in (
        (AddNdsRateState, Action.NDS_RATES_CREATE),
        (EditNdsRateState, Action.NDS_RATES_EDIT),
        (ViewNdsRateState, Action.NDS_RATES_VIEW),
    ):
        app.user_actions = [str(perm)]
        st = root.get_substate(cls.get_full_name().split("."))
        ev = st.on_load() if cls is AddNdsRateState else st.on_load("5")
        assert _redirect_path(ev) == routes.CATALOG_NDS_RATES


def test_owner_and_storage_balance_positions_aggregation_and_search(session, rx_session, places):
    w1, w2, _site, owner1, owner2 = places
    cat = ProductCategoryService().add_one(models.ProductCategory(title="Кабельна продукція"), "admin")
    cable = ProductCatalogService().add_one(
        models.ProductCatalog(
            title="Вита пара UTP",
            unit="м",
            divisible=True,
            capacity=305,
            id_category=cat.id,
        ),
        "admin",
    )
    router = ProductCatalogService().add_one(
        models.ProductCatalog(
            title="Маршрутизатор Pro",
            unit="шт",
            uniq=True,
            id_category=cat.id,
        ),
        "admin",
    )
    extra = ProductCatalogService().add_one(
        models.ProductCatalog(title="Конектор RJ45", unit="шт", id_category=cat.id),
        "admin",
    )

    make_unit(session, cable, w1, owner1, count=150.0)
    make_unit(session, cable, w2, owner1, count=155.0)
    u_rtr = make_unit(session, router, w1, owner1, count=1.0, serial="SN-RTR-7788")
    u_rtr.excluded_from_accounting = True
    session.add(u_rtr)
    make_unit(session, extra, w1, owner2, count=20.0)
    session.commit()

    owner_svc = OwnerService()
    rows_o1, has_more_o1 = owner_svc.get_owner_positions(owner1.id, limit=1, offset=0)
    assert len(rows_o1) == 1
    assert has_more_o1 is True

    all_o1, more_all_o1 = owner_svc.get_owner_positions(owner1.id, limit=50, offset=0)
    assert more_all_o1 is False
    by_cat_id = {r.catalog_id: r for r in all_o1}
    assert set(by_cat_id.keys()) == {cable.id, router.id}
    assert by_cat_id[cable.id].total_stock == 305.0
    assert by_cat_id[cable.id].units_count == 2
    assert by_cat_id[cable.id].peers_count == 2
    assert by_cat_id[router.id].excluded_count == 1
    assert by_cat_id[router.id].has_excluded is True

    # Пошук позиції каталогу за серійним номером вхідної одиниці
    by_sn, _ = owner_svc.get_owner_positions(owner1.id, search="7788")
    assert [r.catalog_id for r in by_sn] == [router.id]

    # Для об'єкта w1 peers_count рахує унікальних власників по кожній позиції
    storage_svc = StorageService()
    rows_w1, _ = storage_svc.get_storage_positions(w1.id)
    w1_map = {r.catalog_id: r for r in rows_w1}
    assert set(w1_map.keys()) == {cable.id, router.id, extra.id}
    assert w1_map[cable.id].total_stock == 150.0
    assert w1_map[cable.id].peers_count == 1


def test_dynamic_viewport_pagination_clamp_and_page_preservation(monkeypatch):
    import reflex as rx

    from TrifleSklad.states.owner import ListOwnerState

    reloads: list[tuple[int, int]] = []

    def _fake_reload(self):
        reloads.append((self._limit_items, self._current_page))

    monkeypatch.setattr(ListOwnerState, "_reload_list", _fake_reload)

    root = rx.State(_reflex_internal_init=True)
    state = root.get_substate(ListOwnerState.get_full_name().split("."))
    state._limit_items = 20
    state._current_page = 3  # верхній видимий індекс = 40

    # Невалідні значення та незмінений ліміт не викликають _reload_list
    state.apply_viewport_page_size(0)
    state.apply_viewport_page_size(-5)
    state.apply_viewport_page_size(20)
    assert reloads == []

    # Зменшення до 10 зберігає верхню видиму позицію (індекс 40 -> сторінка 5)
    state.apply_viewport_page_size(10)
    assert state._limit_items == 10
    assert state._current_page == 5
    assert state._resolve_initial_limit(20) == 10

    # Кламп нижньої (4) і верхньої (100) меж
    state.apply_viewport_page_size(2)
    assert state._limit_items == 4
    state.apply_viewport_page_size(500)
    assert state._limit_items == 100
    assert len(reloads) == 3


def test_lookup_row_click_rbac_dispatch(monkeypatch):
    import reflex as rx

    from TrifleSklad.states.app import AppState
    from TrifleSklad.states.nds_rate import ListNdsRateState
    from TrifleSklad.states.payment_type import ListPaymentTypeState

    monkeypatch.setattr(ListPaymentTypeState, "_load_history", lambda self, rec_id: None)
    monkeypatch.setattr(ListNdsRateState, "_load_history", lambda self, rec_id: None)

    root = rx.State(_reflex_internal_init=True)
    app = root.get_substate(AppState.get_full_name().split("."))
    app.auth_token = models.AuthToken(token="tok-lookup", id_user="tester")
    app.user = models.User(login="tester", id_worker=1, salt="s", password_hash="h")

    pt = root.get_substate(ListPaymentTypeState.get_full_name().split("."))
    pt.items = [models.PaymentType(id=7, title="Безготівка", description="Рахунок", is_default=True)]

    # 1. Без прав клік по рядку не відкриває модалки
    app.user_actions = [str(Action.PAYMENT_TYPE_LIST)]
    pt.on_row_click(7, "Безготівка")
    assert pt.form_open is False and pt.history_open is False

    # 2. Лише з історією відкривається модалка історії
    app.user_actions = [str(Action.PAYMENT_TYPE_LIST), str(Action.PAYMENT_TYPE_HISTORY)]
    pt.on_row_click(7, "Безготівка")
    assert pt.history_open is True and pt.form_open is False

    # 3. За наявності права редагування пріоритетно відкривається модалка редагування
    pt.history_open = False
    app.user_actions = [
        str(Action.PAYMENT_TYPE_LIST),
        str(Action.PAYMENT_TYPE_HISTORY),
        str(Action.PAYMENT_TYPE_EDIT),
    ]
    pt.on_row_click(7, "Безготівка")
    assert pt.form_open is True and pt.form_mode == "edit" and pt.form_id == 7

    nds = root.get_substate(ListNdsRateState.get_full_name().split("."))
    nds.items = [models.NDSRate(id=3, title="ПДВ 20%", rate=20.0)]
    app.user_actions = [str(Action.NDS_RATES_LIST), str(Action.NDS_RATES_HISTORY)]
    nds.on_row_click(3, "ПДВ 20%")
    assert nds.history_open is True and nds.form_open is False

    nds.history_open = False
    app.user_actions = [str(Action.NDS_RATES_LIST), str(Action.NDS_RATES_EDIT)]
    nds.on_row_click(3, "ПДВ 20%")
    assert nds.form_open is True and nds.form_mode == "edit" and nds.form_id == 3
    assert nds.form_rate_input == "20"


def test_product_view_kpi_cards_divisible_and_indivisible(session, rx_session, places):
    wh1, _wh2, site, owner1, _owner2 = places
    dept = models.Storage(
        type=StorageType.DEPARTMENT,
        title="Монтажний відділ",
        id_responsible=1,
    )
    client = models.Storage(
        type=StorageType.CLIENT,
        title="Клієнт Альфа",
        id_responsible=1,
    )
    session.add_all([dept, client])
    session.flush()

    cat = ProductCategoryService().add_one(models.ProductCategory(title="Тест KPI"), "admin")
    prod_svc = ProductCatalogService()

    cable = prod_svc.add_one(
        models.ProductCatalog(
            title="Кабель KPI",
            unit="бух",
            capacity_unit="м",
            divisible=True,
            capacity=100.0,
            id_category=cat.id,
        ),
        "admin",
    )
    router = prod_svc.add_one(
        models.ProductCatalog(
            title="Роутер KPI",
            unit="шт",
            uniq=True,
            divisible=False,
            id_category=cat.id,
        ),
        "admin",
    )
    empty_prod = prod_svc.add_one(
        models.ProductCatalog(
            title="Порожній подільний",
            unit="бух",
            capacity_unit="м",
            divisible=True,
            capacity=50.0,
            id_category=cat.id,
        ),
        "admin",
    )

    make_unit(session, cable, wh1, owner1, count=100.0)
    make_unit(session, cable, wh1, owner1, count=75.0)
    u_cable_site = make_unit(session, cable, site, owner1, count=25.0)
    u_cable_site.excluded_from_accounting = True
    make_unit(session, cable, dept, owner1, count=50.0)
    make_unit(session, cable, client, owner1, count=50.0)

    make_unit(session, router, wh1, owner1, count=1.0, serial="KPI-1")
    u_r_wh2 = make_unit(session, router, wh1, owner1, count=1.0, serial="KPI-2")
    u_r_wh2.excluded_from_accounting = True
    make_unit(session, router, dept, owner1, count=1.0, serial="KPI-3")
    make_unit(session, router, client, owner1, count=1.0, serial="KPI-4")
    session.add_all([u_cable_site, u_r_wh2])
    session.commit()

    kpi_cable = prod_svc.get_catalog_kpi_stats(cable.id)
    assert kpi_cable.total_label == "5 бух (300 м)"
    assert kpi_cable.warehouse_label == "2 бух (175 м)"
    assert kpi_cable.sites_label == "2 бух (75 м)"
    assert kpi_cable.clients_label == "1 бух (50 м)"
    assert kpi_cable.excluded_label == "1 бух"
    assert kpi_cable.excluded_count == 1

    kpi_router = prod_svc.get_catalog_kpi_stats(router.id)
    assert kpi_router.total_label == "4 шт"
    assert kpi_router.warehouse_label == "2 шт"
    assert kpi_router.sites_label == "1 шт"
    assert kpi_router.clients_label == "1 шт"
    assert kpi_router.excluded_label == "1 шт"

    kpi_empty = prod_svc.get_catalog_kpi_stats(empty_prod.id)
    assert kpi_empty.total_label == "0 бух (0 м)"
    assert kpi_empty.warehouse_label == "0 бух (0 м)"
    assert kpi_empty.sites_label == "0 бух (0 м)"
    assert kpi_empty.clients_label == "0 бух (0 м)"
    assert kpi_empty.excluded_label == "0 бух"


def test_product_and_owner_storage_type_filters_and_multicolumn_sort(session, rx_session, places):
    wh1, _wh2, site, owner1, owner2 = places
    client = models.Storage(type=StorageType.CLIENT, title="Клієнт Сорт", id_responsible=1)
    session.add(client)
    session.flush()

    cat = ProductCategoryService().add_one(models.ProductCategory(title="Мережа"), "admin")
    prod_svc = ProductCatalogService()
    owner_svc = OwnerService()

    sw = prod_svc.add_one(
        models.ProductCatalog(title="Комутатор", unit="шт", uniq=True, id_category=cat.id),
        "admin",
    )
    patch = prod_svc.add_one(
        models.ProductCatalog(title="Адаптер", unit="шт", id_category=cat.id),
        "admin",
    )

    make_unit(session, sw, wh1, owner2, count=1.0, serial="SN-B")
    make_unit(session, sw, wh1, owner1, count=1.0, serial="SN-A")
    make_unit(session, sw, site, owner1, count=1.0, serial="SN-S")
    make_unit(session, sw, client, owner1, count=1.0, serial="SN-C")
    make_unit(session, patch, wh1, owner1, count=1.0)
    make_unit(session, patch, wh1, owner1, count=1.0)
    make_unit(session, patch, client, owner1, count=1.0)
    session.commit()

    # Позиція ТМЦ: фільтр за замовчуванням [WAREHOUSE] + порожній вибір + мульти-сорт
    bd_wh = prod_svc.get_storage_breakdown(sw.id, storage_types=[StorageType.WAREHOUSE])
    assert len(bd_wh) == 2
    assert all(r.storage_type == StorageType.WAREHOUSE for r in bd_wh)

    assert prod_svc.get_storage_breakdown(sw.id, storage_types=[]) == []

    bd_all_sorted = prod_svc.get_storage_breakdown(
        sw.id,
        storage_types=[StorageType.WAREHOUSE, StorageType.TECHNICAL_SITE, StorageType.CLIENT],
        sort_specs=[("storage_type", "desc"), ("owner_title", "asc")],
    )
    assert [r.storage_type for r in bd_all_sorted] == [
        StorageType.CLIENT,
        StorageType.TECHNICAL_SITE,
        StorageType.WAREHOUSE,
        StorageType.WAREHOUSE,
    ]
    assert bd_all_sorted[2].owner_title == owner1.title
    assert bd_all_sorted[3].owner_title == owner2.title

    opts_wh = prod_svc.get_storage_options_for_catalog(sw.id, storage_types=[StorageType.WAREHOUSE])
    assert [sid for _t, sid in opts_wh] == [str(wh1.id)]

    units_wh, _ = prod_svc.get_units_for_catalog(
        sw.id,
        storage_types=[StorageType.WAREHOUSE],
        sort_specs=[("owner", "asc"), ("serial_number", "asc")],
    )
    assert [u.serial_number for u in units_wh] == ["SN-A", "SN-B"]

    # Власник: фільтр типів місць + мульти-сорт у позиціях, одиницях і за об'єктами
    pos_wh, _ = owner_svc.get_owner_positions(
        owner1.id,
        storage_types=[StorageType.WAREHOUSE],
        sort_specs=[("total_stock", "desc"), ("title", "asc")],
    )
    assert [(p.title, p.total_stock) for p in pos_wh] == [("Адаптер", 2.0), ("Комутатор", 1.0)]
    assert owner_svc.get_owner_positions(owner1.id, storage_types=[]) == ([], False)

    own_units_cl, _ = owner_svc.get_owner_units(
        owner1.id,
        storage_types=[StorageType.CLIENT],
        sort_specs=[("title", "asc"), ("serial_number", "desc")],
    )
    assert [u.catalog_title for u in own_units_cl] == ["Адаптер", "Комутатор"]

    own_bd = owner_svc.get_owner_storage_breakdown(
        owner1.id,
        storage_types=[StorageType.WAREHOUSE, StorageType.CLIENT],
        sort_specs=[("units_count", "desc"), ("storage_title", "asc")],
    )
    assert [(r.storage_id, r.units_count) for r in own_bd] == [(wh1.id, 3), (client.id, 2)]


def test_movements_type_filter_and_client_supplier_view_sorting(session, rx_session, places, monkeypatch):
    import reflex as rx

    from TrifleSklad.states.product import ViewProductsState

    wh1, wh2, site, owner1, _owner2 = places
    client = models.Storage(type=StorageType.CLIENT, title="Клієнт Движ", id_responsible=1)
    sup = SupplierService().add_one(models.Supplier(title="Постачальник Сорт"), "admin")
    pt1 = PaymentTypeService().add_one(models.PaymentType(title="Готівка Сорт"), "admin")
    pt2 = PaymentTypeService().add_one(models.PaymentType(title="Аванс Сорт"), "admin")
    nds = NdsRateService().add_one(models.NDSRate(title="ПДВ 20%", rate=20.0), "admin")
    session.add(client)
    session.flush()

    cat = ProductCategoryService().add_one(models.ProductCategory(title="Обладнання"), "admin")
    prod_svc = ProductCatalogService()
    st_svc = StorageService()
    sup_svc = SupplierService()

    item = prod_svc.add_one(
        models.ProductCatalog(title="Термінал", unit="шт", uniq=True, id_category=cat.id),
        "admin",
    )
    u1 = make_unit(session, item, client, owner1, count=1.0, serial="SN-101")
    u2 = make_unit(session, item, client, owner1, count=1.0, serial="SN-102")
    u3 = make_unit(session, item, wh1, owner1, count=1.0, serial="SN-103")

    m_mov = make_movement(
        session,
        MovementsType.MOVEMENT,
        [u3],
        incoming_storage=wh1,
        incoming_owner=owner1,
        destination_storage=wh2,
        destination_owner=owner1,
        date="2026-12-01",
    )
    m_iss = make_movement(
        session,
        MovementsType.ISSUE,
        [u3],
        incoming_storage=wh1,
        incoming_owner=owner1,
        destination_storage=site,
        destination_owner=owner1,
        date="2026-12-02",
    )
    m_cl1 = make_movement(
        session,
        MovementsType.CLIENT_ISSUE,
        [u1],
        incoming_storage=wh1,
        incoming_owner=owner1,
        destination_storage=client,
        destination_owner=owner1,
        date="2026-12-03",
    )
    session.add(
        models.ClientIssue(
            id=m_cl1.id,
            id_recipient=1,
            contract_number="ДГ-200",
            installation_address="вул. Б",
        )
    )
    m_cl2 = make_movement(
        session,
        MovementsType.CLIENT_ISSUE,
        [u2],
        incoming_storage=wh1,
        incoming_owner=owner1,
        destination_storage=client,
        destination_owner=owner1,
        date="2026-12-04",
    )
    session.add(
        models.ClientIssue(
            id=m_cl2.id,
            id_recipient=1,
            contract_number="ДГ-100",
            installation_address="вул. А",
        )
    )
    m_ret = make_movement(
        session,
        MovementsType.RETURN,
        [u1],
        incoming_storage=client,
        incoming_owner=owner1,
        destination_storage=wh1,
        destination_owner=owner1,
        date="2026-12-05",
    )

    adm1 = make_movement(
        session,
        MovementsType.ADMISSION,
        [u1],
        destination_storage=wh1,
        destination_owner=owner1,
        date="2026-12-01",
    )
    adm1.total_cost = 500.0
    adm2 = make_movement(
        session,
        MovementsType.ADMISSION,
        [u2],
        destination_storage=wh1,
        destination_owner=owner1,
        date="2026-12-02",
    )
    adm2.total_cost = 250.0
    session.add_all([adm1, adm2])
    session.add_all(
        [
            models.Admission(
                id=adm1.id,
                id_payment_type=pt1.id,
                id_supplier=sup.id,
                id_nds_rate=nds.id,
                invoice_number="INV-B",
            ),
            models.Admission(
                id=adm2.id,
                id_payment_type=pt2.id,
                id_supplier=sup.id,
                id_nds_rate=nds.id,
                invoice_number="INV-A",
            ),
        ]
    )
    session.commit()
    assert m_mov.id > 0 and m_iss.id > 0 and m_ret.id > 0

    # Фільтр рухів товару + сортування
    mov_only_issue, _ = prod_svc.get_movements_page(
        item.id, movement_types=[MovementsType.ISSUE, MovementsType.RETURN], sort_specs=[("date", "asc")]
    )
    assert [r.id for r in mov_only_issue] == [m_iss.id, m_ret.id]

    # Фільтр рухів об'єкта та видач клієнта
    wh_movs, _ = st_svc.get_storage_movements_page(
        wh1.id, movement_types=[MovementsType.ADMISSION], sort_specs=[("date", "asc")]
    )
    assert [r.id for r in wh_movs] == [adm1.id, adm2.id]

    cl_ret, _ = st_svc.get_storage_movements_page(
        client.id, only_client_issues=True, movement_types=[MovementsType.RETURN]
    )
    assert [r.id for r in cl_ret] == [m_ret.id]

    # Сортування пристроїв клієнта за договором та адресою монтажу
    devs_sorted, _ = st_svc.get_client_devices(
        client.id, sort_specs=[("contract_number", "asc")]
    )
    assert [d.contract_number for d in devs_sorted] == ["ДГ-100", "ДГ-200"]

    # Сортування постачань постачальника за сумою / оплатою
    adms_sorted, _ = sup_svc.get_supplier_admissions_page(
        sup.id, sort_specs=[("payment_type", "asc"), ("total_cost", "desc")]
    )
    assert [a.invoice_number for a in adms_sorted] == ["INV-A", "INV-B"]

    # Цикл перемикання мульти-сортування у CatalogViewMixin
    monkeypatch.setattr(ViewProductsState, "_on_table_sort_changed", lambda self, tbl: None)
    root = rx.State(_reflex_internal_init=True)
    vp = root.get_substate(ViewProductsState.get_full_name().split("."))
    vp._reset_view_filters_and_sorts()
    vp.toggle_table_sort("stocks", "total_count")
    assert vp._get_table_sort("stocks") == [("total_count", "asc")]
    vp.toggle_table_sort("stocks", "owner_title")
    assert vp._get_table_sort("stocks") == [("total_count", "asc"), ("owner_title", "asc")]
    assert vp.multi_sort_has_multiple["stocks"] is True
    assert vp.multi_sort_indices["stocks:owner_title"] == 2


@pytest.mark.anyio
async def test_catalog_sidebar_tree_default_closed_and_resets_on_transitions(rx_session, monkeypatch):
    import time

    import reflex as rx

    from TrifleSklad.states.app import AppState
    from TrifleSklad.states.catalog_hub import CatalogHubState
    from TrifleSklad.states.catalog_sidebar import CatalogSidebarState

    root = rx.State(_reflex_internal_init=True)
    app = root.get_substate(AppState.get_full_name().split("."))
    app.auth_token = models.AuthToken(token="tok-sidebar", id_user="tester")
    app.user = models.User(login="tester", id_worker=1, salt="s", password_hash="h")
    app.user_actions = [str(Action.PRODUCTS_LIST), str(Action.CATEGORIES_LIST)]

    sidebar = root.get_substate(CatalogSidebarState.get_full_name().split("."))
    assert sidebar.catalog_tree_open is False

    # Повторний монтаж сайдбара (вхід у «Каталог» з іншого розділу) скидає відкрите дерево,
    # навіть якщо дані сайдбара ще у межах 0.8-секундного кешу.
    monkeypatch.setattr(CatalogSidebarState, "_reload_sidebar_data", lambda self: None)
    sidebar.catalog_tree_open = True
    sidebar._sidebar_loaded = True
    sidebar._sidebar_dirty = False
    sidebar._loaded_for_login = "tester"
    sidebar._last_loaded_at = time.monotonic()
    sidebar.ensure_loaded()
    assert sidebar.catalog_tree_open is False

    # Перехід на /catalog (навіть зсередини розділу «Каталог») також закриває дерево категорій.
    sidebar.toggle_catalog_tree()
    assert sidebar.catalog_tree_open is True
    hub = root.get_substate(CatalogHubState.get_full_name().split("."))
    async for _ in hub.on_load():
        pass
    assert sidebar.catalog_tree_open is False


def test_lookup_tables_render_without_admissions_counter(session, rx_session):
    import reflex as rx

    from TrifleSklad.states.nds_rate import ListNdsRateState
    from TrifleSklad.states.payment_type import ListPaymentTypeState
    from TrifleSklad.views import nds_rate as nds_rate_views
    from TrifleSklad.views import payment_type as payment_type_views

    session.add(models.PaymentType(title="Готівка", description=None, is_default=True))
    session.add(models.NDSRate(title="ПДВ 20%", rate=20.0, description=None, is_default=True))
    session.commit()

    root = rx.State(_reflex_internal_init=True)
    pt_state = root.get_substate(ListPaymentTypeState.get_full_name().split("."))
    pt_state._reload_list()
    assert len(pt_state.items) == 1
    assert isinstance(pt_state.items[0], models.PaymentType)

    nds_state = root.get_substate(ListNdsRateState.get_full_name().split("."))
    nds_state._reload_list()
    assert len(nds_state.items) == 1
    assert isinstance(nds_state.items[0], models.NDSRate)

    pt_rendered = str(payment_type_views._table().render())
    nds_rendered = str(nds_rate_views._table().render())
    assert "Постачань" not in pt_rendered
    assert "Постачань" not in nds_rendered



