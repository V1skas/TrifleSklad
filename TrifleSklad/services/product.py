from typing import Dict, List, Optional, Tuple

import reflex as rx
from sqlalchemy.exc import SQLAlchemyError

from TrifleSklad.dao.product import ProductDao
from TrifleSklad.models import Product
from TrifleSklad.services.errors import ServiceError


class ProductService:
    """Сервіс операцій над фізичними одиницями ТМЦ (власник `rx.session()`)."""

    # ── Читання ──────────────────────────────────────────────────────────

    def get_by_id_with_relationships(self, id: int) -> Optional[Product]:
        with rx.session() as session:
            product = ProductDao.get_by_id_with_relationships(session, id)
            if product is not None:
                session.expunge(product)
            return product

    def get_acquisition_cost(self, product_id: int) -> Optional[float]:
        with rx.session() as session:
            return ProductDao.get_acquisition_cost(session, product_id)

    def get_available_on_warehouses_by_catalog(
        self, catalog_id: int, include_ids: Optional[List[int]] = None
    ) -> List[Product]:
        with rx.session() as session:
            products = ProductDao.get_available_on_warehouses_by_catalog(
                session, catalog_id, include_ids=include_ids
            )
            if products:
                session.expunge_all()
            return products

    def get_filtered_paginated_by_owner_storage(
        self,
        owner_id: int,
        storage_id: int,
        exclude_ids: List[int],
        search: str = "",
        catalog_id: int = -1,
        category_id: int = -1,
        min_remaining: Optional[int] = None,
        fullness: str = "all",
        accounting: str = "all",
        offset: int = 0,
        limit: int = 30,
    ) -> Tuple[List[Product], bool]:
        with rx.session() as session:
            products, has_more = ProductDao.get_filtered_paginated_by_owner_storage(
                session,
                owner_id=owner_id,
                storage_id=storage_id,
                exclude_ids=exclude_ids,
                search=search,
                catalog_id=catalog_id,
                category_id=category_id,
                min_remaining=min_remaining,
                fullness=fullness,
                accounting=accounting,
                offset=offset,
                limit=limit,
            )
            if products:
                session.expunge_all()
            return products, has_more

    def get_categories_by_owner_storage(
        self, owner_id: int, storage_id: int, exclude_ids: Optional[List[int]] = None
    ) -> List[Tuple[int, str]]:
        with rx.session() as session:
            return ProductDao.get_categories_by_owner_storage(
                session, owner_id, storage_id, exclude_ids=exclude_ids
            )

    def get_catalog_options_by_owner_storage(
        self,
        owner_id: int,
        storage_id: int,
        category_id: int = -1,
        exclude_ids: Optional[List[int]] = None,
    ) -> List[Tuple[int, str]]:
        with rx.session() as session:
            return ProductDao.get_catalog_options_by_owner_storage(
                session,
                owner_id,
                storage_id,
                category_id=category_id,
                exclude_ids=exclude_ids,
            )

    def get_units_for_mass_select(
        self,
        owner_id: int,
        storage_id: int,
        catalog_id: int,
        exclude_ids: List[int],
        full_only: bool,
        capacity: float,
        limit: int,
        no_fixed: bool = False,
    ) -> List[Product]:
        with rx.session() as session:
            products = ProductDao.get_units_for_mass_select(
                session,
                owner_id=owner_id,
                storage_id=storage_id,
                catalog_id=catalog_id,
                exclude_ids=exclude_ids,
                full_only=full_only,
                capacity=capacity,
                limit=limit,
                no_fixed=no_fixed,
            )
            if products:
                session.expunge_all()
            return products

    def get_units_for_measure(
        self,
        owner_id: int,
        storage_id: int,
        catalog_id: int,
        exclude_ids: List[int],
        limit: int = 500,
    ) -> List[Product]:
        with rx.session() as session:
            products = ProductDao.get_units_for_measure(
                session,
                owner_id=owner_id,
                storage_id=storage_id,
                catalog_id=catalog_id,
                exclude_ids=exclude_ids,
                limit=limit,
            )
            if products:
                session.expunge_all()
            return products

    def get_stock_totals_by_owner_storage(
        self,
        owner_id: int,
        storage_id: int,
        catalog_id: int,
        exclude_ids: List[int],
    ) -> Tuple[int, int]:
        with rx.session() as session:
            return ProductDao.get_stock_totals_by_owner_storage(
                session, owner_id, storage_id, catalog_id, exclude_ids
            )

    # ── Мутації ──────────────────────────────────────────────────────────

    def split_product(self, parent_id: int, amount: float) -> Product:
        try:
            with rx.session() as session:
                session.expire_on_commit = False
                child = ProductDao.split(session, parent_id, amount)
                session.commit()
                session.expunge_all()
                return child
        except ValueError as e:
            raise ServiceError(str(e)) from e
        except SQLAlchemyError as e:
            raise ServiceError(f"Помилка: {e}") from e

    def delete_list(self, ids: List[int]) -> None:
        if not ids:
            return
        try:
            with rx.session() as session:
                ProductDao.soft_delete(session, ids)
                session.commit()
        except SQLAlchemyError as e:
            raise ServiceError(f"Помилка: {e}") from e

    def undelete_list(self, ids: List[int]) -> None:
        if not ids:
            return
        try:
            with rx.session() as session:
                ProductDao.restore(session, ids)
                session.commit()
        except SQLAlchemyError as e:
            raise ServiceError(f"Помилка: {e}") from e

    def update_owner_storage(
        self, ids: List[int], owner_id: int, storage_id: int
    ) -> None:
        if not ids:
            return
        try:
            with rx.session() as session:
                ProductDao.relocate(session, ids, owner_id, storage_id)
                session.commit()
        except SQLAlchemyError as e:
            raise ServiceError(f"Помилка: {e}") from e

    def update_storage(self, ids: List[int], storage_id: int) -> None:
        if not ids:
            return
        try:
            with rx.session() as session:
                ProductDao.relocate_storage(session, ids, storage_id)
                session.commit()
        except SQLAlchemyError as e:
            raise ServiceError(f"Помилка: {e}") from e

    def apply_issue_relocation(
        self, ids: List[int], owner_id: int, storage_id: int
    ) -> None:
        if not ids:
            return
        try:
            with rx.session() as session:
                units = ProductDao.get_by_ids(session, ids, with_catalog=False)
                ProductDao.apply_issue_relocation(session, units, owner_id, storage_id)
                session.commit()
        except SQLAlchemyError as e:
            raise ServiceError(f"Помилка: {e}") from e

    def update_serial_numbers(self, serials: Dict[int, str]) -> None:
        if not serials:
            return
        try:
            with rx.session() as session:
                ProductDao.set_serial_numbers(session, serials)
                session.commit()
        except SQLAlchemyError as e:
            raise ServiceError(f"Помилка: {e}") from e

    def set_excluded_flags(self, mapping: Dict[int, bool]) -> None:
        if not mapping:
            return
        try:
            with rx.session() as session:
                ProductDao.set_excluded_flags(session, mapping)
                session.commit()
        except SQLAlchemyError as e:
            raise ServiceError(f"Помилка: {e}") from e

    def apply_excluded_flags_for_movement(
        self, movement_id: int, excluded_by_id: Dict[int, bool]
    ) -> None:
        if not excluded_by_id:
            return
        try:
            with rx.session() as session:
                ProductDao.apply_excluded_flags_for_movement(
                    session, movement_id, excluded_by_id
                )
                session.commit()
        except SQLAlchemyError as e:
            raise ServiceError(f"Помилка: {e}") from e
