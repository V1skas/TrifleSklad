from typing import List, Optional, Tuple


def apply_order_by(
    statement,
    sort_map: dict,
    sort_specs: Optional[List[Tuple[str, str]]] = None,
    tie_breaker_col=None,
    sort_by: Optional[str] = None,
    sort_dir: Optional[str] = None,
    default_col: str = "id",
    default_dir: str = "desc",
):
    clauses = []
    if not sort_specs and sort_by:
        sort_specs = [(sort_by, sort_dir or default_dir)]

    if sort_specs:
        for col_name, direction in sort_specs:
            if col_name in sort_map:
                expr = sort_map[col_name]
                dir_lower = (direction or "asc").lower()
                order_clause = expr.asc() if dir_lower == "asc" else expr.desc()
                clauses.append(order_clause)

    if not clauses:
        default_expr = sort_map.get(default_col, tie_breaker_col)
        if default_expr is not None:
            order_clause = (
                default_expr.asc() if default_dir.lower() == "asc" else default_expr.desc()
            )
            clauses.append(order_clause)

    if tie_breaker_col is not None:
        has_id_spec = bool(sort_specs and any(c == "id" for c, _ in sort_specs))
        if not has_id_spec:
            clauses.append(tie_breaker_col.desc())

    return statement.order_by(*clauses)
