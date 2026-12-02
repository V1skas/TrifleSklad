from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import func

from TrifleSklad import routes
from TrifleSklad.declared import (
    format_amount,
    movements_status_list,
    movements_type_list,
)
from TrifleSklad.models import Movement, Product, ProductCatalog
from TrifleSklad.services.catalog_dto import CatalogMovementRow


def normalize_search(value: Optional[str]) -> str:
    """Нормалізує рядок пошуку до обрізаного нижнього регістру."""
    return value.strip().lower() if value and value.strip() else ""


def like_ci(column: Any, term: str):
    """Регістронезалежний LIKE для SQLite (через hook lower) та MySQL."""
    return func.lower(column).like(f"%{term}%")


def short_date(value: Any) -> str:
    """Форматує дату руху до YYYY-MM-DD без падіння на datetime/None."""
    if value is None:
        return "—"
    text = str(value).strip()
    if not text:
        return "—"
    return text[:10] if len(text) >= 10 else text


def unit_remain_text(unit: Product, catalog: Optional[ProductCatalog]) -> str:
    """Людиночитний залишок одиниці ТМЦ з урахуванням подільності та ∞."""
    if catalog is None:
        return format_amount(unit.count)
    unit_name = f" {catalog.unit}".rstrip() if catalog.unit else ""
    if not catalog.divisible:
        return f"{format_amount(unit.count)}{unit_name}"
    cnt = format_amount(unit.count)
    if catalog.no_fixed_capacity:
        return f"{cnt}/∞{unit_name}"
    if catalog.capacity and catalog.capacity > 0:
        return f"{cnt}/{format_amount(catalog.capacity)}{unit_name}"
    return f"{cnt}{unit_name}"


def apply_sort_specs(
    statement,
    sort_specs: Optional[Sequence[Tuple[str, str]]],
    column_map: Dict[str, Any],
    default_order: Tuple[Any, ...],
):
    """Додає ORDER BY за списком пар (column_key, 'asc'|'desc') із безпечним фолбэком."""
    clauses: List[Any] = []
    for col_key, direction in sort_specs or []:
        col_expr = column_map.get(col_key)
        if col_expr is None:
            continue
        clauses.append(col_expr.desc() if direction == "desc" else col_expr.asc())
    if clauses:
        return statement.order_by(*clauses)
    return statement.order_by(*default_order)


def build_movement_row(
    m: Movement,
    *,
    qty_label: str = "",
) -> CatalogMovementRow:
    """Перетворює ORM-рух у плоский DTO для Drawer та 360°-вкладок."""
    type_label = movements_type_list.get(m.type, "—")
    status_label = (
        movements_status_list[m.status]
        if 0 <= m.status < len(movements_status_list)
        else "—"
    )
    src = m.incoming_storage.title if m.incoming_storage is not None else "—"
    dst = m.destination_storage.title if m.destination_storage is not None else "—"
    if m.incoming_storage is not None and m.destination_storage is not None:
        route = f"{src} → {dst}"
    elif m.destination_storage is not None:
        route = f"→ {dst}"
    elif m.incoming_storage is not None:
        route = f"{src} →"
    else:
        route = "—"

    src_owner = m.incoming_owner.title if m.incoming_owner is not None else "—"
    dst_owner = m.destination_owner.title if m.destination_owner is not None else "—"
    if m.incoming_owner is not None and m.destination_owner is not None:
        owner_route = f"{src_owner} → {dst_owner}"
    elif m.destination_owner is not None:
        owner_route = f"→ {dst_owner}"
    elif m.incoming_owner is not None:
        owner_route = f"{src_owner} →"
    else:
        owner_route = "—"

    cost = f"{m.total_cost:.2f}" if m.total_cost is not None else "—"
    return CatalogMovementRow(
        id=m.id,
        type_label=type_label,
        date=short_date(m.date),
        route=route,
        owner_route=owner_route,
        status=m.status,
        status_label=status_label,
        qty_label=qty_label,
        total_cost_label=cost,
        url=routes.movement_view_url(m.type, m.id),
    )


def format_reasons_message(prefix: str, reasons: List[str]) -> str:
    """Збирає зрозуміле повідомлення блокування видалення зі списку причин."""
    if not reasons:
        return ""
    return f"{prefix}: {'; '.join(reasons)}."
