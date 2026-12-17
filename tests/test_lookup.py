"""Тести для ядра AsyncCombobox: LookupService та LookupMixin."""

from typing import List, Tuple

import reflex as rx

from TrifleSklad import models
from TrifleSklad.declared import MovementsStatus, MovementsType, StorageType
from TrifleSklad.services.lookup_service import LookupService
from TrifleSklad.states.lookup_mixin import LOOKUP_ALL, LookupMixin
from tests.conftest import make_unit


class _DummyLookupState(LookupMixin, rx.State):
    events: List[Tuple[str, str]] = []

    def on_lookup_selected(self, slot: str, item_id: str):
        self.events = self.events + [(slot, item_id)]


def _make_dummy_state() -> _DummyLookupState:
    return _DummyLookupState(_reflex_internal_init=True)


def test_cyrillic_search_and_directory_sorting(session):
    s1 = models.Storage(title="Їжак-площадка", type=StorageType.TECHNICAL_SITE, address="Київ, вул. Івана Франка")
    s2 = models.Storage(title="абрикос-склад", type=StorageType.WAREHOUSE, address="Дніпро")
    s3 = models.Storage(title="Бровари-клієнт", type=StorageType.CLIENT, address="Бровари")
    s_del = models.Storage(title="Їжак архівний", type=StorageType.WAREHOUSE, address="", is_deleted=True)
    session.add_all([s1, s2, s3, s_del])

    w1 = models.Worker(fio="Яковенко Олег", position="Інженер")
    w2 = models.Worker(fio="Іваненко Євген", position="Монтажник")
    sup1 = models.Supplier(title="ТзОВ «ЄвроКабель»", edrpou="12345678")
    sup2 = models.Supplier(title="АгроТех", edrpou="87654321")
    session.add_all([w1, w2, sup1, sup2])
    session.commit()

    # Сортування довідників (case-insensitive) і фільтр type_in
    all_storages = LookupService.search_page(session, "storage")
    assert [opt.label for opt in all_storages.items] == [
        "абрикос-склад",
        "Бровари-клієнт",
        "Їжак-площадка",
    ]
    assert "Склад" in all_storages.items[0].subtitle  # mixed types -> показує тип

    only_warehouses = LookupService.search_page(
        session, "storage", filters={"type_in": [StorageType.WAREHOUSE]}
    )
    assert [opt.label for opt in only_warehouses.items] == ["абрикос-склад"]
    assert only_warehouses.items[0].subtitle == "Дніпро"  # один тип -> лише адреса

    # Пошук кирилицею по назві та адресі (без урахування регістру)
    by_cyr_title = LookupService.search_page(session, "storage", query="ЇЖАК")
    assert [opt.label for opt in by_cyr_title.items] == ["Їжак-площадка"]

    by_address = LookupService.search_page(session, "storage", query="франка")
    assert [opt.label for opt in by_address.items] == ["Їжак-площадка"]

    # Worker & Supplier
    workers = LookupService.search_page(session, "worker", query="іван")
    assert [opt.label for opt in workers.items] == ["Іваненко Євген"]
    assert workers.items[0].subtitle == "Монтажник"

    suppliers = LookupService.search_page(session, "supplier", query="єврокабель")
    assert [opt.label for opt in suppliers.items] == ["ТзОВ «ЄвроКабель»"]


def test_pagination_and_has_more(session):
    for idx in range(35):
        session.add(models.Supplier(title=f"Постачальник {idx:03d}"))
    session.commit()

    page1 = LookupService.search_page(session, "supplier", offset=0, limit=30)
    assert len(page1.items) == 30
    assert page1.has_more is True

    page2 = LookupService.search_page(session, "supplier", offset=30, limit=30)
    assert len(page2.items) == 5
    assert page2.has_more is False


def test_product_catalog_subtree_and_exclude_ids(session):
    root_cat = models.ProductCategory(title="Мережа")
    session.add(root_cat)
    session.commit()
    child_cat = models.ProductCategory(title="Комутатори", id_parent=root_cat.id)
    other_cat = models.ProductCategory(title="Інструмент")
    session.add_all([child_cat, other_cat])
    session.commit()

    p1 = models.ProductCatalog(title="Патчкорд", unit="шт", id_category=root_cat.id)
    p2 = models.ProductCatalog(title="Свіч 24p", unit="шт", id_category=child_cat.id)
    p3 = models.ProductCatalog(title="Перфоратор", unit="шт", id_category=other_cat.id)
    session.add_all([p1, p2, p3])
    session.commit()

    subtree = LookupService.search_page(
        session, "product_catalog", filters={"category_id": root_cat.id}
    )
    assert {opt.label for opt in subtree.items} == {"Патчкорд", "Свіч 24p"}

    excluded = LookupService.search_page(
        session,
        "product_catalog",
        filters={"category_id": root_cat.id, "exclude_ids": [p1.id]},
    )
    assert [opt.label for opt in excluded.items] == ["Свіч 24p"]


def test_sale_sorting_desc_and_search(session, catalog, places):
    _, device = catalog
    warehouse, _, _, owner, _ = places
    w1 = models.Worker(fio="Сидоров Іван")
    w2 = models.Worker(fio="Коваленко Марія")
    session.add_all([w1, w2])
    session.commit()

    def _create_sale(sale_id: int, date_str: str, worker: models.Worker, client_info: str, status: int, returned: bool = False):
        unit = make_unit(session, device, warehouse, owner, serial=f"SN-{sale_id}", is_deleted=not returned)
        m = models.Movement(
            id=sale_id,
            type=MovementsType.SALE,
            id_user="admin",
            id_incoming_storage=warehouse.id,
            id_incoming_owner=owner.id,
            date=date_str,
            comment="",
            status=status,
            total_cost=100.0,
        )
        session.add(m)
        session.flush()
        session.add(
            models.MovementProductsCatalog(
                id_movement=sale_id,
                id_product_catalog=device.id,
                count=1,
                price=100.0,
                products=[unit],
            )
        )
        session.add(models.Sale(id=sale_id, id_responsible=worker.id, client_info=client_info))
        session.commit()

    _create_sale(2, "2026-01-10", w1, "ФОП Петренко", MovementsStatus.CLOSED)
    _create_sale(100, "2026-02-15", w2, "ТОВ Схід", MovementsStatus.CREATED)
    _create_sale(105, "2026-03-01", w1, "Скасований", MovementsStatus.CANCELED)
    _create_sale(110, "2026-03-05", w1, "Вже повернено", MovementsStatus.CLOSED, returned=True)

    # Sale.id DESC: 110, 100, 2 (105 скасований і не потрапляє)
    res_all = LookupService.search_page(session, "sale")
    assert [int(opt.id) for opt in res_all.items] == [110, 100, 2]

    # only_returnable виключає 110 (всі одиниці повернуті), але include_id лишає 110 для Edit
    res_ret = LookupService.search_page(session, "sale", filters={"only_returnable": True})
    assert [int(opt.id) for opt in res_ret.items] == [100, 2]

    res_edit = LookupService.search_page(
        session, "sale", filters={"only_returnable": True, "include_id": 110}
    )
    assert [int(opt.id) for opt in res_edit.items] == [110, 100, 2]

    # Пошук за номером, клієнтом, датою і відповідальним
    assert [opt.id for opt in LookupService.search_page(session, "sale", query="№100").items] == ["100"]
    assert [opt.id for opt in LookupService.search_page(session, "sale", query="схід").items] == ["100"]
    assert [opt.id for opt in LookupService.search_page(session, "sale", query="2026-01-10").items] == ["2"]
    assert [opt.id for opt in LookupService.search_page(session, "sale", query="коваленко").items] == ["100"]


def test_resolve_label_includes_deleted_records(session):
    archived_storage = models.Storage(title="Старий склад №9", type=StorageType.WAREHOUSE, is_deleted=True)
    archived_worker = models.Worker(fio="Архівний Співробітник", is_deleted=True)
    archived_catalog = models.ProductCatalog(title="Архівний кабель", unit="м", is_deleted=True)
    session.add_all([archived_storage, archived_worker, archived_catalog])
    session.commit()

    assert LookupService.resolve_label(session, "storage", archived_storage.id) == "Старий склад №9"
    assert LookupService.resolve_label(session, "worker", archived_worker.id) == "Архівний Співробітник"
    resolved = LookupService.resolve_labels(
        session, "product_catalog", [archived_catalog.id, 999999]
    )
    assert len(resolved) == 1
    assert resolved[0].label == "Архівний кабель"


def test_lookup_mixin_lifecycle(rx_session, session):
    suppliers = [models.Supplier(title=f"Пост-{i:02d}") for i in range(35)]
    session.add_all(suppliers)
    session.commit()
    first_id = str(suppliers[0].id)

    state = _make_dummy_state()
    state.lookup_init_slot("supplier", "supplier", selected_id=first_id)
    slot = state.lookup_slots["supplier"]
    assert slot.selected_id == first_id
    assert slot.selected_label == "Пост-00"
    assert slot.items == []  # ліниве завантаження: до відкриття список порожній

    # Відкриття поповера підтягує перші 30 записів
    state.lookup_open_change("supplier", True)
    slot = state.lookup_slots["supplier"]
    assert slot.is_open is True
    assert len(slot.items) == 30
    assert slot.has_more is True

    # infinite_scroll підвантажує решту 5 записів
    state.lookup_load_more("supplier")
    slot = state.lookup_slots["supplier"]
    assert len(slot.items) == 35
    assert slot.has_more is False

    # Повторний load_more коли has_more == False — без ефекту
    state.lookup_load_more("supplier")
    assert len(state.lookup_slots["supplier"].items) == 35

    # Пошук оновлює список і скидає offset
    state.lookup_search("supplier", "пост-34")
    slot = state.lookup_slots["supplier"]
    assert [opt.label for opt in slot.items] == ["Пост-34"]
    assert slot.has_more is False

    # Вибір запису закриває поповер, скидає search і викликає хук
    picked = slot.items[0]
    state.lookup_select("supplier", picked.id, picked.label)
    slot = state.lookup_slots["supplier"]
    assert slot.is_open is False
    assert slot.search == ""
    assert slot.selected_id == picked.id
    assert slot.selected_label == "Пост-34"
    assert state.events[-1] == ("supplier", picked.id)

    # Фільтр із allow_all=True та скиданням
    state.lookup_init_slot("filter_sup", "supplier", allow_all=True)
    assert state.lookup_slots["filter_sup"].selected_id == LOOKUP_ALL
    state.lookup_set_value("filter_sup", picked.id)
    assert state.lookup_slots["filter_sup"].selected_label == "Пост-34"
    state.lookup_clear("filter_sup")
    assert state.lookup_slots["filter_sup"].selected_id == LOOKUP_ALL
    assert state.lookup_slots["filter_sup"].selected_label == ""
    assert state.events[-1] == ("filter_sup", LOOKUP_ALL)

    # lookup_update_filters з reset_selection=True
    state.lookup_update_filters("filter_sup", {"extra": 1}, reset_selection=True)
    assert state.lookup_slots["filter_sup"].filters == {"extra": 1}
    assert state.lookup_slots["filter_sup"].selected_id == LOOKUP_ALL
