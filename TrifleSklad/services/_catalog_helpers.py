from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import case, func, or_, select as sa_select
from sqlmodel import Session, col

from TrifleSklad import routes
from TrifleSklad.declared import (
    format_amount,
    format_transferred_qty,
    measure_unit,
    movements_status_list,
    movements_type_list,
    whole_unit_label,
)
from TrifleSklad.models import Movement, Product, ProductCatalog, ProductCategory, Storage
from TrifleSklad.services.catalog_dto import BalancePositionRow, CatalogMovementRow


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
    m_unit = measure_unit(bool(catalog.divisible), catalog.unit, catalog.capacity_unit)
    unit_name = f" {m_unit}" if m_unit else ""
    if not catalog.divisible:
        return f"{format_amount(unit.count)}{unit_name}"
    cnt = format_amount(unit.count)
    if catalog.no_fixed_capacity:
        return f"{cnt}/∞{unit_name}"
    if catalog.capacity and catalog.capacity > 0:
        return f"{cnt}/{format_amount(catalog.capacity)}{unit_name}"
    return f"{cnt}{unit_name}"


def format_catalog_kpi_qty(
    total_qty: float,
    units_cnt: int,
    divisible: bool,
    unit: str,
    capacity_unit: Optional[str] = None,
) -> str:
    """Форматує значення для верхніх KPI-карток позиції ТМЦ:
    - для подільного товару: `3 бух (250 м)` (якщо unit порожній — `3 од. (...)`);
    - для неподільного товару: `5 шт`.
    """
    amt = format_amount(total_qty)
    if divisible:
        w_unit = whole_unit_label(unit)
        c_unit = measure_unit(True, unit, capacity_unit)
        inner = f"{amt} {c_unit}".strip()
        return f"{int(units_cnt)} {w_unit} ({inner})"
    unit_clean = (unit or "").strip()
    return f"{amt} {unit_clean}".strip()


def toggle_sort_specs(
    current_specs: Sequence[Tuple[str, str]],
    column: str,
    default_specs: Sequence[Tuple[str, str]],
) -> List[Tuple[str, str]]:
    """Цикл мульти-сортування за колонкою: ASC -> DESC -> зняття (фолбек на default)."""
    specs = list(current_specs)
    default = list(default_specs)
    if specs == default and (not default or column != default[0][0]):
        return [(column, "asc")]
    col_idx = next((i for i, (c, _) in enumerate(specs) if c == column), None)
    if col_idx is None:
        specs.append((column, "asc"))
    else:
        current_dir = specs[col_idx][1]
        if current_dir == "asc":
            specs[col_idx] = (column, "desc")
        else:
            specs.pop(col_idx)
    return specs if specs else list(default)


def apply_sort_specs(
    statement,
    sort_specs: Optional[Sequence[Tuple[str, str]]],
    column_map: Dict[str, Any],
    default_order: Tuple[Any, ...],
):
    """Додає ORDER BY за списком пар (column_key, 'asc'|'desc') із детермінованим tie-breaker."""
    clauses: List[Any] = []
    for col_key, direction in sort_specs or []:
        col_expr = column_map.get(col_key)
        if col_expr is None:
            continue
        exprs = col_expr if isinstance(col_expr, tuple) else (col_expr,)
        for expr in exprs:
            clauses.append(expr.desc() if direction == "desc" else expr.asc())
    if clauses:
        return statement.order_by(*clauses, *default_order)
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


def query_balance_positions(
    session: Session,
    *,
    owner_id: Optional[int] = None,
    storage_id: Optional[int] = None,
    storage_types: Optional[Sequence[int]] = None,
    search: Optional[str] = None,
    sort_specs: Optional[Sequence[Tuple[str, str]]] = None,
    limit: int = 50,
    offset: int = 0,
) -> Tuple[List[BalancePositionRow], bool]:
    """Повертає агреговані позиції каталогу на балансі власника або об'єкта/клієнта."""
    if storage_types is not None and len(storage_types) == 0:
        return [], False

    peer_expr = (
        func.count(func.distinct(col(Product.id_storage)))
        if owner_id is not None
        else func.count(func.distinct(col(Product.id_owner)))
    )
    total_sum_expr = func.coalesce(func.sum(col(Product.count)), 0.0)
    excl_sum_expr = func.sum(case((col(Product.excluded_from_accounting) == True, 1), else_=0))

    stmt = (
        sa_select(
            col(ProductCatalog.id),
            col(ProductCatalog.title),
            col(ProductCatalog.unit),
            col(ProductCatalog.capacity_unit),
            col(ProductCatalog.uniq),
            col(ProductCatalog.divisible),
            col(ProductCatalog.capacity),
            col(ProductCatalog.no_fixed_capacity),
            col(ProductCategory.title),
            total_sum_expr,
            func.count(col(Product.id)),
            peer_expr,
            excl_sum_expr,
        )
        .join(ProductCatalog, col(ProductCatalog.id) == col(Product.id_product_catalog))
        .outerjoin(ProductCategory, col(ProductCategory.id) == col(ProductCatalog.id_category))
        .where(col(Product.is_deleted) == False)
    )
    if storage_types is not None:
        stmt = stmt.join(Storage, col(Storage.id) == col(Product.id_storage)).where(
            col(Storage.type).in_(list(storage_types))
        )
    if owner_id is not None:
        stmt = stmt.where(col(Product.id_owner) == owner_id)
    if storage_id is not None:
        stmt = stmt.where(col(Product.id_storage) == storage_id)

    term = normalize_search(search)
    if term:
        stmt = stmt.where(
            or_(
                like_ci(col(ProductCatalog.title), term),
                like_ci(func.coalesce(col(ProductCategory.title), ""), term),
                like_ci(func.coalesce(col(Product.serial_number), ""), term),
            )
        )

    stmt = stmt.group_by(
        col(ProductCatalog.id),
        col(ProductCatalog.title),
        col(ProductCatalog.unit),
        col(ProductCatalog.capacity_unit),
        col(ProductCatalog.uniq),
        col(ProductCatalog.divisible),
        col(ProductCatalog.capacity),
        col(ProductCatalog.no_fixed_capacity),
        col(ProductCategory.title),
    )
    col_map = {
        "title": func.lower(col(ProductCatalog.title)),
        "category": func.lower(func.coalesce(col(ProductCategory.title), "")),
        "params": (col(ProductCatalog.uniq), col(ProductCatalog.divisible), excl_sum_expr),
        "total_stock": total_sum_expr,
        "peers_count": peer_expr,
    }
    stmt = apply_sort_specs(
        stmt,
        sort_specs,
        col_map,
        (func.lower(col(ProductCatalog.title)).asc(), col(ProductCatalog.id).asc()),
    )
    stmt = stmt.offset(offset).limit(limit + 1)

    raw_rows = list(session.execute(stmt).all())
    has_more = len(raw_rows) > limit
    result: List[BalancePositionRow] = []
    for (
        cat_id,
        cat_title,
        unit,
        capacity_unit,
        uniq,
        divisible,
        capacity,
        no_fixed_capacity,
        category_title,
        total_stock_raw,
        units_cnt_raw,
        peers_cnt_raw,
        excl_cnt_raw,
    ) in raw_rows[:limit]:
        total_stock = float(total_stock_raw or 0.0)
        units_cnt = int(units_cnt_raw or 0)
        excl_cnt = int(excl_cnt_raw or 0)
        unit_str = (unit or "").strip()
        cap_unit_str = (capacity_unit or "").strip()
        stock_unit = measure_unit(bool(divisible), unit_str, cap_unit_str)
        if no_fixed_capacity:
            cap_label = "∞"
        elif divisible:
            cap_label = format_amount(capacity)
        else:
            cap_label = "—"
        result.append(
            BalancePositionRow(
                catalog_id=int(cat_id),
                title=str(cat_title or "—"),
                category_title=str(category_title or "—"),
                unit=unit_str,
                capacity_unit=cap_unit_str,
                whole_unit_label=whole_unit_label(unit_str),
                uniq=bool(uniq),
                divisible=bool(divisible),
                no_fixed_capacity=bool(no_fixed_capacity),
                capacity_label=cap_label,
                total_stock=total_stock,
                total_stock_label=f"{format_amount(total_stock)} {stock_unit}".strip(),
                units_count=units_cnt,
                units_count_label=format_transferred_qty(
                    total_stock,
                    units_cnt,
                    bool(divisible),
                    float(capacity or 0),
                    bool(no_fixed_capacity),
                ),
                peers_count=int(peers_cnt_raw or 0),
                excluded_count=excl_cnt,
                has_excluded=excl_cnt > 0,
                product_url=f"{routes.CATALOG_PRODUCTS_VIEW_ID}{int(cat_id)}",
            )
        )
    return result, has_more
