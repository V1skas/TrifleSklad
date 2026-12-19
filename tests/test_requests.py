import pytest

from TrifleSklad import models
from TrifleSklad.audit import get_audit_history, parse_changes
from TrifleSklad.services.product import ProductService
from TrifleSklad.declared import MovementsType, RequestStatus
from TrifleSklad.movement.products.backend import ProductsMovementListState
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.request import RequestService
from TrifleSklad.states.request import (
    AddRequestsState,
    format_request_position_qty_with_units,
    format_request_units_summary,
    prefill_movement_from_request,
)
from tests.conftest import make_unit


def test_catalog_sorted_alphabetically_and_filtered(session, rx_session):
    """У формі заявки позиції каталогу відсортовані за абеткою та фільтруються
    рядком пошуку (зі збереженням уже обраної позиції у списку)."""
    z_item = models.ProductCatalog(title="Ящик монтажний", unit="шт", divisible=False, uniq=False)
    a_item = models.ProductCatalog(title="Антена LTE", unit="шт", divisible=False, uniq=True)
    m_item = models.ProductCatalog(title="Медіаконвертер", unit="шт", divisible=False, uniq=True)
    session.add_all([z_item, a_item, m_item])
    session.commit()

    state = AddRequestsState()
    state._load_form_lists()
    state.lookup_open_change("catalog_position", True)

    titles = [opt.label for opt in state.lookup_slots["catalog_position"].items]
    assert titles == ["Антена LTE", "Медіаконвертер", "Ящик монтажний"]

    state.lookup_search("catalog_position", "медіа")
    assert [
        opt.label for opt in state.lookup_slots["catalog_position"].items
    ] == ["Медіаконвертер"]

    # Після вибору позиції selected_label зберігається у слоті незалежно від пошуку.
    state.lookup_select("catalog_position", str(a_item.id), a_item.title)
    assert state.new_position_catalog == str(a_item.id)
    assert state.lookup_slots["catalog_position"].selected_label == "Антена LTE"


def test_available_warehouse_units_filter(session, rx_session, catalog, places):
    """У вибір конкретного ТМЦ потрапляють лише живі одиниці на складах (WAREHOUSE),
    а видалені або ті, що вже на площадці, ігноруються."""
    cable, device = catalog
    warehouse, warehouse2, site, owner, owner2 = places

    u_wh1 = make_unit(session, device, warehouse, owner, serial="SN-001")
    u_wh2 = make_unit(session, device, warehouse2, owner2, serial="SN-002")
    _u_site = make_unit(session, device, site, owner, serial="SN-SITE")
    _u_del = make_unit(session, device, warehouse, owner, serial="SN-DEL", is_deleted=True)

    available = ProductService().get_available_on_warehouses_by_catalog(device.id)
    assert [u.id for u in available] == [u_wh1.id, u_wh2.id]
    assert available[0].storage.title == "Склад №1"
    assert available[0].owner.title == "Власник"


def test_position_with_concrete_units_whole_and_divisible_part(
    session, rx_session, catalog, places
):
    """При виборі конкретних одиниць ТМЦ кількість цілих визначається автоматично:
    K (якщо частина не задана) або K - 1 + частина з K-ї одиниці (для подільного ТМЦ)."""
    cable, device = catalog
    warehouse, _warehouse2, _site, owner, _owner2 = places

    dev1 = make_unit(session, device, warehouse, owner, serial="SN-10")
    dev2 = make_unit(session, device, warehouse, owner, serial="SN-20")
    drum1 = make_unit(session, cable, warehouse, owner, count=100)
    drum2 = make_unit(session, cable, warehouse, owner, count=60)

    state = AddRequestsState()
    state._load_form_lists()

    # 1) Неподільний унікальний ТМЦ: 2 конкретні одиниці -> count=2, part=0
    state.open_position_dialog()
    state.set_new_position_catalog(str(device.id))
    assert len(state.available_units) == 2
    state.toggle_position_unit(dev1.id, True)
    state.toggle_position_unit(dev2.id, True)
    assert state.new_position_count == "2"
    state.add_position()

    assert len(state.positions) == 1
    cid, title, count, part, unit_ids, units_badge, detail_rows = state.positions[0]
    assert (cid, title, count, part, unit_ids) == (
        device.id,
        "Роутер",
        2,
        0,
        [dev1.id, dev2.id],
    )
    assert "2 од." in units_badge
    assert len(detail_rows) == 2

    # 2) Подільний ТМЦ: 2 бухти (100 м і 60 м) + частина 45 м -> 1 ціла + 45 м
    state.open_position_dialog()
    state.set_new_position_catalog(str(cable.id))
    state.toggle_position_unit(drum1.id, True)
    state.toggle_position_unit(drum2.id, True)
    assert state.new_position_max_part == 59  # залишок 2-ї бухти 60 м -> макс. частина 59 м

    # Перевищення залишку обраної бухти блокується
    state.set_new_position_part("75")
    toast = state.add_position()
    assert toast is not None
    assert len(state.positions) == 1

    # Коректна частина 45 м -> count = K - 1 = 1 ціла, part = 45 м
    state.set_new_position_part("45")
    assert state.new_position_count == "1"
    state.add_position()

    assert len(state.positions) == 2
    cid2, _title2, count2, part2, unit_ids2, units_badge2, detail_rows2 = state.positions[1]
    assert (cid2, count2, part2, unit_ids2) == (
        cable.id,
        1,
        45,
        [drum1.id, drum2.id],
    )
    assert "2 од." in units_badge2
    assert len(detail_rows2) == 2


def test_request_dao_persists_concrete_units_and_records_audit(
    session, rx_session, catalog, places
):
    """Збереження та редагування заявки зберігає прив'язку конкретних одиниць
    у requests_products і фіксує їх в історії аудиту."""
    cable, device = catalog
    warehouse, _warehouse2, site, owner, _owner2 = places
    worker = models.Worker(fio="Іваненко І.І.", phone="0501112233")
    session.add(worker)
    session.commit()

    dev1 = make_unit(session, device, warehouse, owner, serial="SN-A1")
    dev2 = make_unit(session, device, warehouse, owner, serial="SN-A2")
    drum1 = make_unit(session, cable, warehouse, owner, count=80)

    req = models.Request(
        type=MovementsType.ISSUE,
        id_author="admin",
        id_responsible=worker.id,
        id_destination_storage=site.id,
        date="2026-10-23",
        comment="Терміново",
        status=RequestStatus.NEW,
        products_catalog=[
            models.RequestProductsCatalog(
                id_product_catalog=device.id, count=1, part_amount=None
            ),
            models.RequestProductsCatalog(
                id_product_catalog=cable.id, count=0, part_amount=30
            ),
        ],
    )
    svc = RequestService()
    created = svc.add_one(
        req,
        "admin",
        position_units={device.id: [dev1.id], cable.id: [drum1.id]},
    )
    req_id = created.id

    loaded = svc.get_by_id_with_relationships(req_id)
    assert loaded is not None
    by_cat = {pc.id_product_catalog: pc for pc in loaded.products_catalog}
    assert [u.id for u in by_cat[device.id].products] == [dev1.id]
    assert [u.id for u in by_cat[cable.id].products] == [drum1.id]
    assert "SN-A1" in format_request_units_summary(by_cat[device.id].products, device)
    assert f"ID {drum1.id}" in format_request_position_qty_with_units(by_cat[cable.id])

    # Редагування: замінюємо dev1 -> dev2
    svc.edit_one(
        {
            "id": req_id,
            "type": MovementsType.ISSUE,
            "id_responsible": worker.id,
            "id_destination_storage": site.id,
            "comment": "Терміново",
            "positions": [
                (device.id, 1, 0, [dev2.id]),
                (cable.id, 0, 30, [drum1.id]),
            ],
        },
        "admin",
    )

    reloaded = svc.get_by_id_with_relationships(req_id)
    by_cat_after = {pc.id_product_catalog: pc for pc in reloaded.products_catalog}
    assert [u.id for u in by_cat_after[device.id].products] == [dev2.id]

    logs = get_audit_history(session, "requests", req_id)
    assert len(logs) == 2
    update_action = parse_changes(logs[0])
    assert any(
        line.kind == "changed"
        and f"id:{dev1.id}" in (line.old or "")
        and f"id:{dev2.id}" in (line.new or "")
        for line in update_action.lines
    )


def test_prefill_movement_from_request_sets_storage_owner_items_and_split(
    session, rx_session, catalog, places
):
    """Під час обробки заявки (або вибору заявки у видачі/продажу) конкретні
    одиниці ТМЦ автоматично підставляють склад, власника, список одиниць та
    режим розділення для подільного ТМЦ із заданою частиною."""
    cable, device = catalog
    warehouse, _warehouse2, site, owner, _owner2 = places
    worker = models.Worker(fio="Петренко П.П.", phone="0509998877")
    session.add(worker)
    session.commit()

    dev1 = make_unit(session, device, warehouse, owner, serial="SN-777")
    drum1 = make_unit(session, cable, warehouse, owner, count=100)
    drum2 = make_unit(session, cable, warehouse, owner, count=80)

    req = models.Request(
        type=MovementsType.ISSUE,
        id_author="admin",
        id_responsible=worker.id,
        id_destination_storage=site.id,
        date="2026-10-23",
        status=RequestStatus.NEW,
        products_catalog=[
            models.RequestProductsCatalog(
                id_product_catalog=device.id, count=1, part_amount=None
            ),
            models.RequestProductsCatalog(
                id_product_catalog=cable.id, count=1, part_amount=35
            ),
        ],
    )
    svc = RequestService()
    created = svc.add_one(
        req,
        "admin",
        position_units={device.id: [dev1.id], cable.id: [drum1.id, drum2.id]},
    )

    loaded = svc.get_by_id_with_relationships(created.id)
    products_state = ProductsMovementListState()

    st_id, ow_id = prefill_movement_from_request(loaded, products_state)
    assert st_id == warehouse.id
    assert ow_id == owner.id
    assert products_state.filter_by_storage == warehouse.id
    assert products_state.filter_by_owner == owner.id
    assert [u.id for u in products_state.items] == [dev1.id, drum1.id, drum2.id]
    # Перша бухта передається цілком, друга — ділиться на 35 м
    assert products_state.split_mode[drum1.id] is False
    assert products_state.split_mode[drum2.id] is True
    assert products_state.split_amount[drum2.id] == "35"


def test_single_warehouse_and_owner_lock_in_form(session, rx_session, catalog, places):
    """Вибір ТМЦ з одного складу та власника блокує вибір ТМЦ з іншого складу/власника
    у наступних позиціях цієї ж заявки."""
    cable, device = catalog
    warehouse, warehouse2, _site, owner, owner2 = places

    dev_wh1 = make_unit(session, device, warehouse, owner, serial="DEV-WH1")
    dev_wh2 = make_unit(session, device, warehouse2, owner2, serial="DEV-WH2")
    drum_wh1 = make_unit(session, cable, warehouse, owner, count=50)
    drum_wh2 = make_unit(session, cable, warehouse2, owner2, count=50)

    state = AddRequestsState()
    state._load_form_lists()

    # Спершу блокування немає
    assert state.is_source_locked is False

    # Додаємо позицію 1 з dev_wh1 (warehouse, owner)
    state.open_position_dialog()
    state.set_new_position_catalog(str(device.id))
    state.toggle_position_unit(dev_wh1.id, True)
    state.add_position()

    # Тепер зафіксовано склад та власник
    assert state.is_source_locked is True
    assert state.locked_storage_id == warehouse.id
    assert state.locked_owner_id == owner.id
    assert warehouse.title in state.locked_source_label

    # Відкриваємо діалог для позиції 2 (кабель)
    state.open_position_dialog()
    state.set_new_position_catalog(str(cable.id))
    # filtered_available_units показує лише одиниці з зафіксованого складу і власника
    filtered_uids = [u[0] for u in state.filtered_available_units]
    assert drum_wh1.id in filtered_uids
    assert drum_wh2.id not in filtered_uids

    # Спроба додати ТМЦ з іншого складу напряму повертає попередження
    toast = state.toggle_position_unit(drum_wh2.id, True)
    assert toast is not None
    assert drum_wh2.id not in state.new_position_unit_ids

    # Додаємо drum_wh1
    state.toggle_position_unit(drum_wh1.id, True)
    state.add_position()
    assert len(state.positions) == 2

    # Видаляємо обидві позиції — блокування скидається
    state.remove_position(0)
    assert state.is_source_locked is True
    state.remove_position(0)
    assert state.is_source_locked is False


def test_dao_rejects_mixed_warehouses_or_owners(session, rx_session, catalog, places):
    """RequestService валідує, що всі конкретні ТМЦ у заявці належать до одного складу
    і одного власника."""
    cable, device = catalog
    warehouse, warehouse2, site, owner, owner2 = places
    worker = models.Worker(fio="Сидоренко С.С.", phone="0503334455")
    session.add(worker)
    session.commit()

    dev_wh1 = make_unit(session, device, warehouse, owner, serial="SN-W1")
    cable_wh2 = make_unit(session, cable, warehouse2, owner, count=20)
    cable_wh1_diff_owner = make_unit(session, cable, warehouse, owner2, count=20)
    svc = RequestService()

    # 1) Різні склади
    req1 = models.Request(
        type=MovementsType.ISSUE,
        id_author="admin",
        id_responsible=worker.id,
        id_destination_storage=site.id,
        date="2026-10-24",
        status=RequestStatus.NEW,
        products_catalog=[
            models.RequestProductsCatalog(id_product_catalog=device.id, count=1),
            models.RequestProductsCatalog(id_product_catalog=cable.id, count=1),
        ],
    )
    with pytest.raises(ServiceError, match="одного складу"):
        svc.add_one(
            req1,
            "admin",
            position_units={device.id: [dev_wh1.id], cable.id: [cable_wh2.id]},
        )

    # 2) Різні власники
    req2 = models.Request(
        type=MovementsType.ISSUE,
        id_author="admin",
        id_responsible=worker.id,
        id_destination_storage=site.id,
        date="2026-10-24",
        status=RequestStatus.NEW,
        products_catalog=[
            models.RequestProductsCatalog(id_product_catalog=device.id, count=1),
            models.RequestProductsCatalog(id_product_catalog=cable.id, count=1),
        ],
    )
    with pytest.raises(ServiceError, match="одного власника"):
        svc.add_one(
            req2,
            "admin",
            position_units={device.id: [dev_wh1.id], cable.id: [cable_wh1_diff_owner.id]},
        )


def test_view_and_process_expandable_rows(session, rx_session, catalog, places):
    """ViewRequestsState і ProcessRequestsState формують рядки для таблиці з прапорцем
    розкриття (is_expanded) та списком detail_rows."""
    from TrifleSklad.states.request import ProcessRequestsState, ViewRequestsState

    cable, device = catalog
    warehouse, _warehouse2, site, owner, _owner2 = places
    worker = models.Worker(fio="Ковальчук К.К.", phone="0507778899")
    session.add(worker)
    session.commit()

    dev1 = make_unit(session, device, warehouse, owner, serial="DEV-EXP-1")

    req = models.Request(
        type=MovementsType.ISSUE,
        id_author="admin",
        id_responsible=worker.id,
        id_destination_storage=site.id,
        date="2026-10-24",
        status=RequestStatus.NEW,
        products_catalog=[
            models.RequestProductsCatalog(id_product_catalog=device.id, count=1),
        ],
    )
    svc = RequestService()
    created = svc.add_one(
        req, "admin", position_units={device.id: [dev1.id]}
    )
    req_id = created.id

    # ViewRequestsState
    view_state = ViewRequestsState()
    view_state.item = svc.get_by_id_with_relationships(req_id)
    view_state.expanded_positions = {}

    rows = view_state.positions_rows
    assert len(rows) == 1
    cid, title, qty_lbl, badge, has_units, is_exp, detail_rows = rows[0]
    assert has_units is True
    assert is_exp is False
    assert len(detail_rows) == 1
    assert detail_rows[0][0] == dev1.id

    view_state.toggle_position_expand(cid)
    rows_after = view_state.positions_rows
    assert rows_after[0][5] is True  # is_expanded

    # ProcessRequestsState
    proc_state = ProcessRequestsState()
    proc_state.item = svc.get_by_id_with_relationships(req_id)
    proc_state.expanded_positions = {}

    p_rows = proc_state.required_rows
    assert len(p_rows) == 1
    assert p_rows[0][4] is True
    assert p_rows[0][5] is False
    proc_state.toggle_position_expand(cid)
    assert proc_state.required_rows[0][5] is True


def test_catalog_category_filtering(session, rx_session):
    """Випадаючий список вибору позиції підтримує фільтрацію за категоріями,
    комбінування з пошуком та закриття при виборі."""
    cat_net = models.ProductCategory(title="Мережеве обладнання")
    cat_cab = models.ProductCategory(title="Кабельна продукція")
    session.add_all([cat_net, cat_cab])
    session.commit()

    sw = models.ProductCatalog(title="Комутатор 24p", unit="шт", id_category=cat_net.id)
    rt = models.ProductCatalog(title="Маршрутизатор", unit="шт", id_category=cat_net.id)
    utp = models.ProductCatalog(title="Кабель UTP Cat5e", unit="м", id_category=cat_cab.id)
    session.add_all([sw, rt, utp])
    session.commit()

    state = AddRequestsState()
    state._load_form_lists()

    # Опції категорій містять "Всі категорії" та обидві додані категорії
    cat_titles = [c[0] for c in state.catalog_category_options]
    assert "Всі категорії" in cat_titles
    assert "Мережеве обладнання" in cat_titles
    assert "Кабельна продукція" in cat_titles

    # Фільтрація за мережевим обладнанням
    state.set_filter_catalog_category(str(cat_net.id))
    state.lookup_open_change("catalog_position", True)
    filtered_titles = [
        opt.label for opt in state.lookup_slots["catalog_position"].items
    ]
    assert "Комутатор 24p" in filtered_titles
    assert "Маршрутизатор" in filtered_titles
    assert "Кабель UTP Cat5e" not in filtered_titles

    # Комбінація категорії та пошукового запиту
    state.lookup_search("catalog_position", "маршрут")
    assert [
        opt.label for opt in state.lookup_slots["catalog_position"].items
    ] == ["Маршрутизатор"]

    # Вибір позиції через lookup_select закриває поповер і оновлює selected_label
    state.lookup_select("catalog_position", str(rt.id), rt.title)
    slot = state.lookup_slots["catalog_position"]
    assert state.new_position_catalog == str(rt.id)
    assert slot.is_open is False
    assert slot.selected_label == "Маршрутизатор"

    # Відкриття нового діалогу скидає фільтр категорії на 'all'
    state.open_position_dialog()
    assert state.filter_catalog_category == "all"
    assert state.new_position_catalog == ""
    assert state.lookup_slots["catalog_position"].selected_id == ""


def test_request_service_lifecycle_completion_revert_and_delete(session, rx_session, catalog, places):
    """Перевірка mark_completed, get_id_by_movement, блокування edit/delete виконаної
    заявки, revert_completion_by_movement та delete_one."""
    _, device = catalog
    warehouse, _, site, owner, _ = places
    worker = models.Worker(fio="Ткаченко Т.Т.", phone="0501112233")
    session.add(worker)
    session.commit()

    unit = make_unit(session, device, warehouse, owner, serial="LC-1")
    movement = models.Movement(
        type=MovementsType.ISSUE,
        id_user="admin",
        id_incoming_storage=warehouse.id,
        id_incoming_owner=owner.id,
        id_destination_storage=site.id,
        date="2026-10-25",
        comment="",
        status=0,
        total_cost=0.0,
    )
    session.add(movement)
    session.commit()

    svc = RequestService()
    created = svc.add_one(
        models.Request(
            type=MovementsType.ISSUE,
            id_author="admin",
            id_responsible=worker.id,
            id_destination_storage=site.id,
            date="2026-10-25",
            status=RequestStatus.NEW,
            products_catalog=[
                models.RequestProductsCatalog(id_product_catalog=device.id, count=1),
            ],
        ),
        "admin",
        position_units={device.id: [unit.id]},
    )

    assert len(svc.get_open_by_type(MovementsType.ISSUE)) == 1
    total_pages, items = svc.get_paginated(statuses=[RequestStatus.NEW], author_login="admin")
    assert total_pages == 1 and [r.id for r in items] == [created.id]

    # Виконання заявки
    svc.mark_completed(created.id, movement.id, "admin")
    assert svc.get_id_by_movement(movement.id) == created.id
    assert svc.get_open_by_type(MovementsType.ISSUE) == []

    # Виконану заявку не можна редагувати чи видалити
    with pytest.raises(ServiceError, match="виконану заявку"):
        svc.edit_one({"id": created.id, "comment": "blocked"}, "admin")
    with pytest.raises(ServiceError, match="виконану заявку"):
        svc.delete_one(created.id, "admin")

    # Скасування руху повертає заявку у стан «Нова»
    assert svc.revert_completion_by_movement(999999, "admin") is False
    assert svc.revert_completion_by_movement(movement.id, "admin") is True
    assert svc.get_id_by_movement(movement.id) is None
    assert len(svc.get_open_by_type(MovementsType.ISSUE)) == 1

    # Після повернення заявку можна видалити
    assert svc.delete_one(created.id, "admin") is True
    assert svc.get_by_id_with_relationships(created.id) is None


def test_list_request_state_reload_passes_kwargs(rx_session, session, catalog, places):
    """Регресія TS-86: ListRequestState._reload() передає іменовані аргументи
    у RequestService.get_paginated (інакше TypeError на /catalog/requests/)."""
    import reflex as rx

    from TrifleSklad.actions import Action
    from TrifleSklad.states.app import AppState
    from TrifleSklad.states.request import ListRequestsState

    _, device = catalog
    _, _, site, _, _ = places
    worker = models.Worker(fio="Тестовий Отримувач")
    session.add(worker)
    session.commit()

    RequestService().add_one(
        models.Request(
            type=MovementsType.ISSUE,
            id_author="admin",
            id_responsible=worker.id,
            id_destination_storage=site.id,
            date="2026-10-26",
            status=RequestStatus.NEW,
            products_catalog=[
                models.RequestProductsCatalog(id_product_catalog=device.id, count=1),
            ],
        ),
        "admin",
    )

    root = rx.State(_reflex_internal_init=True)
    app_state = root.get_substate(AppState.get_full_name().split("."))
    app_state.auth_token = "test-token"
    app_state.user = session.get(models.User, "admin")
    app_state.user_actions = [Action.REQUESTS_LIST.value]

    state = root.get_substate(ListRequestsState.get_full_name().split("."))
    state._reload()
    assert state._all_pages == 1
    assert len(state.items) == 1


