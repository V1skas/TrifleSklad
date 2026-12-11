"""Тести TS-67: 2 міри вимірювання ТМЦ (`unit` і `capacity_unit`)."""

import asyncio
import inspect
from sqlmodel import Session, select

from TrifleSklad import models
from TrifleSklad.audit.actions.product_catalog import ProductCatalogUpdated
from TrifleSklad.declared import MovementsType, measure_unit, whole_unit_label
from TrifleSklad.services._catalog_helpers import format_catalog_kpi_qty
from TrifleSklad.services.product_catalog import ProductCatalogService
from TrifleSklad.states.admission import MovementProductCatalogAddEditFormState
from TrifleSklad.states.catalog_movements_report import CatalogMovementsReportState
from TrifleSklad.states.product import AddProductsState, EditProductsState
from TrifleSklad.states.stock_by_date_report import StockByDateReportState
from TrifleSklad.states.stock_report import StockReportState
from TrifleSklad.states.units_report import ViewUnitsReportState
from tests.conftest import make_movement, make_unit


def test_measure_unit_and_whole_unit_label_no_fallback():
    """Для подільного ТМЦ `measure_unit` повертає `capacity_unit` без fallback на `unit`."""
    assert measure_unit(True, "бух", "м") == "м"
    assert measure_unit(True, "бух", " м ") == "м"
    assert measure_unit(True, "бух", None) == ""
    assert measure_unit(True, "бух", "   ") == ""
    assert measure_unit(False, "шт", "м") == "шт"
    assert measure_unit(False, " шт ", None) == "шт"
    assert measure_unit(False, None, None) == ""

    assert whole_unit_label("бух") == "бух"
    assert whole_unit_label(" бух ") == "бух"
    assert whole_unit_label(None) == "од."
    assert whole_unit_label("") == "од."
    assert whole_unit_label("   ") == "од."


def _run_event(result) -> list:
    """Допрацьовує Reflex async-генератор або корутину у тесті й повертає всі події."""
    async def _drain():
        if inspect.isasyncgen(result):
            return [ev async for ev in result]
        if inspect.isawaitable(result):
            val = await result
            return [] if val is None else [val]
        return [] if result is None else [result]

    return asyncio.run(_drain())


def test_format_catalog_kpi_qty_with_and_without_capacity_unit():
    """KPI відображає цілу одиницю з `unit` та дробову ємність з `capacity_unit` без fallback."""
    assert format_catalog_kpi_qty(300.0, 5, True, "бух", capacity_unit="м") == "5 бух (300 м)"
    assert format_catalog_kpi_qty(300.0, 5, True, "бух", capacity_unit=None) == "5 бух (300)"
    assert format_catalog_kpi_qty(50.0, 2, True, "", capacity_unit="л") == "2 од. (50 л)"
    assert format_catalog_kpi_qty(4.0, 4, False, "шт") == "4 шт"
    assert format_catalog_kpi_qty(4.0, 4, False, "") == "4"


def test_product_catalog_forms_require_and_clear_capacity_unit(
    session: Session, rx_session, monkeypatch
):
    """У формах каталогу `capacity_unit` обов'язковий для подільного ТМЦ і очищається при вимкненні."""
    import reflex as rx
    from TrifleSklad.states.app import AppState

    category = models.ProductCategory(title="Кабель та арматура")
    session.add(category)
    session.commit()

    monkeypatch.setattr(AppState, "has_permission", lambda self, _action: True)
    app_state = AppState()

    class _AllowedApp:
        user = None

        def has_permission(self, _action):
            return True

    async def _fake_get_state(self, _cls):
        return _AllowedApp()

    monkeypatch.setattr(MovementProductCatalogAddEditFormState, "get_state", _fake_get_state)

    toasts: list[tuple[str, str]] = []
    monkeypatch.setattr(
        rx.toast, "warning", lambda msg, **_kw: toasts.append(("warning", msg)) or ("warning", msg)
    )
    monkeypatch.setattr(
        rx.toast, "error", lambda msg, **_kw: toasts.append(("error", msg)) or ("error", msg)
    )

    def _find_by_title(title: str):
        session.expire_all()
        return session.exec(
            select(models.ProductCatalog).where(models.ProductCatalog.title == title)
        ).first()

    # 1. AddProductsState: обов'язковість при divisible=True
    add_state = AddProductsState(parent_state=app_state)
    add_state.item = models.ProductCatalog(
        title="Вита пара UTP",
        id_category=category.id,
        unit="бух",
        capacity_unit=None,
        divisible=True,
        uniq=False,
        capacity=305.0,
    )
    _run_event(add_state.on_save())
    assert toasts[-1][0] == "warning" and "одиницю виміру ємності" in toasts[-1][1]
    assert _find_by_title("Вита пара UTP") is None

    # Заповнення capacity_unit дозволяє зберегти позицію
    add_state.set_capacity_unit("м")
    _run_event(add_state.on_save())
    saved = _find_by_title("Вита пара UTP")
    assert saved is not None
    assert saved.capacity_unit == "м"

    # Перемикання divisible=False або uniq=True очищає capacity_unit
    add_state.set_divisible(False)
    assert add_state.item.capacity_unit is None
    add_state.set_divisible(True)
    add_state.set_capacity_unit("м")
    add_state.set_uniq(True)
    assert add_state.item.divisible is False
    assert add_state.item.capacity_unit is None

    # 2. EditProductsState: редагування подільного ТМЦ з порожнім capacity_unit блокується до заповнення
    prod_id = saved.id

    edit_state = EditProductsState(parent_state=app_state)
    edit_state.item = ProductCatalogService().get_by_id(prod_id)
    assert edit_state.item is not None
    edit_state.set_capacity_unit("")
    _run_event(edit_state.on_save())
    assert toasts[-1][0] == "warning" and "одиницю виміру ємності" in toasts[-1][1]
    assert ProductCatalogService().get_by_id(prod_id).capacity_unit == "м"

    edit_state.set_capacity_unit("м")
    edit_state.set_divisible(False)
    assert edit_state.item.capacity_unit is None
    edit_state.set_divisible(True)
    edit_state.set_capacity_unit("кг")
    _run_event(edit_state.on_save())

    reloaded = ProductCatalogService().get_by_id(prod_id)
    assert reloaded is not None
    assert reloaded.capacity_unit == "кг"

    # 3. Inline-діалог створення ТМЦ у постачанні
    form_state = MovementProductCatalogAddEditFormState()
    form_state.on_change_new_title("Труба гофрована")
    form_state.on_change_new_category(str(category.id))
    form_state.on_change_new_unit("бух")
    form_state.on_change_new_divisible(True)
    form_state.on_change_new_capacity("50")
    _run_event(form_state.create_product())
    assert toasts[-1][0] == "error" and "одиницю виміру ємності" in toasts[-1][1]
    assert _find_by_title("Труба гофрована") is None

    form_state.on_change_new_capacity_unit("м")
    form_state.on_change_new_divisible(False)
    assert form_state.new_capacity_unit == ""
    form_state.on_change_new_divisible(True)
    form_state.on_change_new_capacity_unit("м")
    form_state.on_change_new_uniq(True)
    assert form_state.new_capacity_unit == ""

    form_state.on_change_new_uniq(False)
    form_state.on_change_new_divisible(True)
    form_state.on_change_new_capacity_unit("м")
    form_state.on_change_new_capacity("50")
    _run_event(form_state.create_product())
    inline_saved = _find_by_title("Труба гофрована")
    assert inline_saved is not None
    assert inline_saved.capacity_unit == "м"


def test_product_catalog_audit_diff_for_capacity_unit(session: Session):
    """Аудит ProductCatalogUpdated фіксує зміну `capacity_unit` з локалізованою міткою."""
    old_item = models.ProductCatalog(
        id=10,
        title="Кабель",
        id_category=1,
        unit="бух",
        capacity_unit=None,
        divisible=True,
        uniq=False,
        capacity=100.0,
    )
    new_item = models.ProductCatalog(
        id=10,
        title="Кабель",
        id_category=1,
        unit="бух",
        capacity_unit="м",
        divisible=True,
        uniq=False,
        capacity=100.0,
    )
    updated = ProductCatalogUpdated.from_diff(old_item, new_item, session)
    assert updated is not None
    assert "capacity_unit" in updated.fields
    assert ProductCatalogUpdated.FIELD_LABELS["capacity_unit"] == "Одиниця виміру ємності"
    assert updated.fields["capacity_unit"].old == "—"
    assert updated.fields["capacity_unit"].new == "м"


def test_reports_use_two_units_and_no_fallback(session: Session, rx_session, places):
    """Усі 4 звіти коректно використовують `unit` / `capacity_unit` і не підставляють `unit` замість порожнього `capacity_unit`."""
    warehouse, _wh2, site, owner, _owner2 = places

    filled = models.ProductCatalog(
        title="Кабель з 2 одиницями",
        unit="бух",
        capacity_unit="м",
        divisible=True,
        uniq=False,
        capacity=100.0,
    )
    legacy_empty = models.ProductCatalog(
        title="Кабель без capacity_unit",
        unit="бух",
        capacity_unit=None,
        divisible=True,
        uniq=False,
        capacity=100.0,
    )
    session.add_all([filled, legacy_empty])
    session.commit()

    u_filled = make_unit(session, filled, warehouse, owner, count=75.0)
    u_empty = make_unit(session, legacy_empty, warehouse, owner, count=40.0)
    make_movement(
        session,
        MovementsType.ADMISSION,
        [u_filled, u_empty],
        destination_storage=warehouse,
        destination_owner=owner,
        date="2026-09-01",
    )
    make_movement(
        session,
        MovementsType.ISSUE,
        [u_filled],
        incoming_storage=warehouse,
        incoming_owner=owner,
        destination_storage=site,
        date="2026-09-02",
    )

    # 1. StockReportState (Поточні залишки)
    stock_state = StockReportState()
    stock_state._reload()
    by_id_stock = {r[0]: r for r in stock_state.rows}
    assert by_id_stock[filled.id][2] == "м"
    assert by_id_stock[filled.id][3] == "75"
    assert by_id_stock[filled.id][4] == "0.75 (1) бух"
    assert by_id_stock[legacy_empty.id][2] == ""
    assert by_id_stock[legacy_empty.id][3] == "40"
    assert by_id_stock[legacy_empty.id][4] == "0.4 (1) бух"

    # 2. StockByDateReportState (Наявність на дату)
    sbd_state = StockByDateReportState()
    sbd_state.target_date = "2026-09-05"
    sbd_state._reload()
    by_id_sbd = {r[0]: r for r in sbd_state.rows}
    assert by_id_sbd[filled.id] == (filled.id, "Кабель з 2 одиницями", "1", "75", "м")
    assert by_id_sbd[legacy_empty.id] == (legacy_empty.id, "Кабель без capacity_unit", "1", "40", "")

    # 3. ViewUnitsReportState (Детальна картка одиниці)
    unit_view = ViewUnitsReportState()
    unit_view.unit = u_filled
    assert unit_view.unit_unit == "бух"
    assert unit_view.unit_capacity_unit == "м"
    assert unit_view.unit_remain_label == "75/100 м"

    unit_view.unit = u_empty
    assert unit_view.unit_unit == "бух"
    assert unit_view.unit_capacity_unit == "—"
    assert unit_view.unit_remain_label == "40/100"

    # 4. CatalogMovementsReportState (Рух за каталогом)
    mov_rep = CatalogMovementsReportState()
    mov_rep._reload()
    by_id_mov = {r[0]: r for r in mov_rep.rows}
    assert by_id_mov[filled.id][3] == "м"
    assert by_id_mov[legacy_empty.id][3] == "—"

    mov_rep._load_movements(filled.id, filled.title)
    assert mov_rep.dialog_unit == "м"
    assert mov_rep.dialog_delivered == "1 бух (75 м)"
    assert mov_rep.dialog_issued == "1 бух (75 м)"

    mov_rep._load_movements(legacy_empty.id, legacy_empty.title)
    assert mov_rep.dialog_unit == "бух"
    assert mov_rep.dialog_delivered == "1 бух (40)"
