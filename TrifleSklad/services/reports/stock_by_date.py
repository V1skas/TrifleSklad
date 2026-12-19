from typing import Dict, List, Optional, Tuple

import reflex as rx
from sqlmodel import Session, select

from TrifleSklad.dao.product_category import ProductCategoryDao
from TrifleSklad.declared import MovementsStatus, MovementsType, measure_unit
from TrifleSklad.models import (
    Movement,
    MovementProducts,
    MovementProductsCatalog,
    Product,
    ProductCatalog,
    Storage,
)


class StockByDateReportService:
    """Сервіс звіту «Наявність ТМЦ на дату»."""

    @staticmethod
    def _reconstruct_units_on_date(
        session: Session,
        target_date: Optional[str] = None,
        catalog_id: Optional[int] = None,
        storage_id: Optional[int] = None,
        exclude_types: Optional[List[int]] = None,
        category_id: Optional[int] = None,
        search: Optional[str] = None,
        accounting: str = "all",
    ) -> List[tuple]:
        exclude_types = exclude_types or []

        storage_stmt = select(Storage.id, Storage.title, Storage.type).where(
            Storage.is_deleted == False
        )
        if storage_id is not None:
            storage_stmt = storage_stmt.where(Storage.id == storage_id)
        if exclude_types:
            storage_stmt = storage_stmt.where(Storage.type.not_in(exclude_types))
        storage_rows = session.exec(storage_stmt).all()
        if not storage_rows:
            return []
        storages_by_id: Dict[int, str] = {row[0]: row[1] for row in storage_rows}

        cat_stmt = select(
            ProductCatalog.id,
            ProductCatalog.title,
            ProductCatalog.unit,
            ProductCatalog.divisible,
            ProductCatalog.uniq,
            ProductCatalog.capacity_unit,
        )
        if catalog_id is not None:
            cat_stmt = cat_stmt.where(ProductCatalog.id == catalog_id)
        if category_id is not None:
            cat_stmt = cat_stmt.where(
                ProductCatalog.id_category.in_(
                    ProductCategoryDao.get_self_and_descendant_ids(category_id, session)
                )
            )
        cat_rows = session.exec(cat_stmt).all()
        if not cat_rows:
            return []
        catalogs_by_id = {
            row[0]: (row[1], measure_unit(bool(row[3]), row[2], row[5]), bool(row[3]), bool(row[4]))
            for row in cat_rows
        }
        eligible_catalog_ids = list(catalogs_by_id.keys())

        prod_rows = session.exec(
            select(
                Product.id,
                Product.serial_number,
                Product.id_product_catalog,
                Product.id_storage,
                Product.id_parent,
                Product.count,
                Product.is_deleted,
                Product.excluded_from_accounting,
            ).where(Product.id_product_catalog.in_(eligible_catalog_ids))
        ).all()
        if not prod_rows:
            return []

        mov_rows = session.exec(
            select(
                MovementProducts.id_product,
                Movement.id,
                Movement.date,
                Movement.type,
                Movement.id_incoming_storage,
                Movement.id_destination_storage,
            )
            .join(
                MovementProductsCatalog,
                MovementProductsCatalog.id == MovementProducts.id_movement_product,
            )
            .join(
                Movement,
                Movement.id == MovementProductsCatalog.id_movement,
            )
            .where(Movement.status != MovementsStatus.CANCELED)
            .where(MovementProductsCatalog.id_product_catalog.in_(eligible_catalog_ids))
            .order_by(Movement.date.asc(), Movement.id.asc())
        ).all()

        movements_by_unit: Dict[int, List[tuple]] = {}
        for prod_id, mov_id, mov_date, mov_type, inc_st, dst_st in mov_rows:
            movements_by_unit.setdefault(prod_id, []).append(
                (mov_id, mov_date or "", mov_type, inc_st, dst_st)
            )

        count_by_id: Dict[int, float] = {}
        parent_by_id: Dict[int, Optional[int]] = {}
        children: Dict[int, List[int]] = {}
        for uid, _sn, _cid, _sid, parent_id, count, is_del, _excluded in prod_rows:
            parent_by_id[uid] = parent_id
            if is_del and uid not in movements_by_unit:
                continue
            count_by_id[uid] = float(count or 0)
            if parent_id is not None:
                children.setdefault(parent_id, []).append(uid)

        receipt_types = (MovementsType.ADMISSION, MovementsType.POSTING)
        direct_adm_date: Dict[int, str] = {}
        for uid, movs in movements_by_unit.items():
            for _mid, mdate, mtype, _inc_st, _dst_st in movs:
                if mtype in receipt_types and mdate:
                    if uid not in direct_adm_date or mdate < direct_adm_date[uid]:
                        direct_adm_date[uid] = mdate

        def get_adm_date(uid: int) -> Optional[str]:
            curr: Optional[int] = uid
            seen_anc: set[int] = set()
            while curr is not None and curr not in seen_anc:
                seen_anc.add(curr)
                if curr in direct_adm_date:
                    return direct_adm_date[curr]
                curr = parent_by_id.get(curr)
            return None

        subtree_cache: Dict[int, float] = {}

        def subtree(root: int) -> float:
            if root in subtree_cache:
                return subtree_cache[root]
            total = 0.0
            stack = [root]
            seen: set[int] = set()
            while stack:
                current = stack.pop()
                if current in seen:
                    continue
                seen.add(current)
                total += count_by_id.get(current, 0.0)
                stack.extend(children.get(current, ()))
            subtree_cache[root] = total
            return total

        term = search.strip().lower() if search else ""
        term_int = int(term) if (term and term.isdigit()) else None

        active_units: List[tuple] = []
        date_limit = target_date.strip() if target_date else ""

        for uid, serial_number, cid, cur_storage_id, parent_id, count, is_del, excluded_from_acc in prod_rows:
            if accounting == "included" and excluded_from_acc:
                continue
            if accounting == "excluded" and not excluded_from_acc:
                continue
            cat_info = catalogs_by_id.get(cid)
            if cat_info is None:
                continue
            cat_title, cat_unit, divisible, uniq = cat_info

            if term:
                sn_lower = (serial_number or "").lower()
                if (
                    term not in cat_title.lower()
                    and term not in sn_lower
                    and (term_int is None or uid != term_int)
                ):
                    continue

            u_movs = movements_by_unit.get(uid, [])

            if not date_limit:
                if is_del:
                    continue
                eff_storage_id = cur_storage_id
                amount = float(count or 0) if divisible else 1.0
            else:
                adm_date = get_adm_date(uid)
                if adm_date is not None and adm_date > date_limit:
                    continue

                movs_up_to = [m for m in u_movs if m[1] <= date_limit]
                movs_up_to.sort(
                    key=lambda m: (
                        0 if m[2] in receipt_types else 1,
                        m[1],
                        m[0],
                    )
                )
                movs_after = [m for m in u_movs if m[1] > date_limit]

                if movs_up_to:
                    if not movs_after:
                        if is_del:
                            continue
                        eff_storage_id = cur_storage_id
                    else:
                        _mid, _mdate, mtype, inc_st, dst_st = movs_up_to[-1]
                        if mtype in receipt_types:
                            eff_storage_id = (
                                dst_st
                                if dst_st is not None
                                else (inc_st if inc_st is not None else cur_storage_id)
                            )
                        elif mtype in (
                            MovementsType.MOVEMENT,
                            MovementsType.RETURN,
                            MovementsType.SALE_RETURN,
                        ):
                            eff_storage_id = dst_st
                        elif mtype in (MovementsType.ISSUE, MovementsType.CLIENT_ISSUE):
                            if uniq:
                                eff_storage_id = dst_st
                            else:
                                continue
                        else:
                            continue
                else:
                    if parent_id is not None or adm_date is not None:
                        continue
                    if movs_after:
                        first_after_type = movs_after[0][2]
                        if first_after_type in receipt_types:
                            continue
                        eff_storage_id = movs_after[0][3]
                    else:
                        if is_del:
                            continue
                        eff_storage_id = cur_storage_id

                if divisible:
                    amount = count_by_id.get(uid, 0.0)
                    for child_id in children.get(uid, ()):
                        child_movs = movements_by_unit.get(child_id)
                        if child_movs and child_movs[0][1] > date_limit:
                            amount += subtree(child_id)
                else:
                    amount = 1.0

            if eff_storage_id is None or eff_storage_id not in storages_by_id:
                continue
            if amount <= 0:
                continue

            active_units.append(
                (
                    uid,
                    serial_number or "",
                    cid,
                    cat_title,
                    cat_unit,
                    divisible,
                    eff_storage_id,
                    storages_by_id[eff_storage_id],
                    amount,
                )
            )

        return active_units

    def get_stock_on_date_grouped(
        self,
        target_date: Optional[str] = None,
        storage_id: Optional[int] = None,
        exclude_types: Optional[List[int]] = None,
        category_id: Optional[int] = None,
        search: Optional[str] = None,
        sort_by: str = "title",
        sort_dir: str = "asc",
        sort_specs: Optional[List[Tuple[str, str]]] = None,
        accounting: str = "all",
    ) -> List[tuple]:
        with rx.session() as session:
            active_units = self._reconstruct_units_on_date(
                session,
                target_date=target_date,
                storage_id=storage_id,
                exclude_types=exclude_types,
                category_id=category_id,
                search=search,
                accounting=accounting,
            )
            grouped: Dict[int, list] = {}
            for (
                _uid,
                _sn,
                cid,
                cat_title,
                cat_unit,
                divisible,
                _sid,
                _stitle,
                amount,
            ) in active_units:
                entry = grouped.get(cid)
                if entry is None:
                    grouped[cid] = [cat_title, cat_unit, amount, 1, divisible]
                else:
                    entry[2] += amount
                    entry[3] += 1

            result = [
                (cid, data[0], data[1], data[2], data[3], data[4])
                for cid, data in grouped.items()
            ]
            if not sort_specs and sort_by:
                sort_specs = [(sort_by, sort_dir or "asc")]

            if sort_specs:
                for col_name, direction in reversed(sort_specs):
                    reverse = (direction or "asc").lower() == "desc"
                    if col_name == "units_count":
                        result.sort(key=lambda r: r[4], reverse=reverse)
                    elif col_name == "total_count":
                        result.sort(
                            key=lambda r: float(r[3]) if r[5] else float(r[4]),
                            reverse=reverse,
                        )
                    elif col_name == "unit":
                        result.sort(key=lambda r: (r[2] or "").lower(), reverse=reverse)
                    else:
                        result.sort(key=lambda r: (r[1] or "").lower(), reverse=reverse)
            else:
                result.sort(key=lambda r: (r[1] or "").lower())
            return result

    def get_stock_on_date_by_storage(
        self,
        target_date: Optional[str] = None,
        catalog_id: Optional[int] = None,
        storage_id: Optional[int] = None,
        exclude_types: Optional[List[int]] = None,
        category_id: Optional[int] = None,
        search: Optional[str] = None,
        accounting: str = "all",
    ) -> List[tuple]:
        with rx.session() as session:
            active_units = self._reconstruct_units_on_date(
                session,
                target_date=target_date,
                catalog_id=catalog_id,
                storage_id=storage_id,
                exclude_types=exclude_types,
                category_id=category_id,
                search=search,
                accounting=accounting,
            )
            grouped: Dict[Tuple[int, int], list] = {}
            for (
                _uid,
                _sn,
                cid,
                cat_title,
                cat_unit,
                divisible,
                sid,
                stitle,
                amount,
            ) in active_units:
                key = (cid, sid)
                entry = grouped.get(key)
                if entry is None:
                    grouped[key] = [cat_title, cat_unit, divisible, stitle, amount, 1]
                else:
                    entry[4] += amount
                    entry[5] += 1

            result = [
                (cid, data[0], data[1], data[2], sid, data[3], data[4], data[5])
                for (cid, sid), data in grouped.items()
            ]
            result.sort(key=lambda r: ((r[1] or "").lower(), (r[5] or "").lower()))
            return result

    def get_stock_on_date_units(
        self,
        target_date: Optional[str],
        catalog_id: int,
        storage_id: int,
        search: Optional[str] = None,
        accounting: str = "all",
    ) -> List[tuple]:
        with rx.session() as session:
            active_units = self._reconstruct_units_on_date(
                session,
                target_date=target_date,
                catalog_id=catalog_id,
                storage_id=storage_id,
                search=search,
                accounting=accounting,
            )
            result = [
                (uid, sn, amount, cat_unit, divisible)
                for (
                    uid,
                    sn,
                    _cid,
                    _cat_title,
                    cat_unit,
                    divisible,
                    _sid,
                    _stitle,
                    amount,
                ) in active_units
            ]
            result.sort(key=lambda r: r[0])
            return result
