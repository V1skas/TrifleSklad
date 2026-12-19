from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import joinedload
from sqlmodel import Session, and_, func, or_, select

from TrifleSklad.dao.product_category import ProductCategoryDao
from TrifleSklad.declared import MovementsType, StorageType
from TrifleSklad.models import (
    Movement,
    MovementProducts,
    MovementProductsCatalog,
    Product,
    ProductCatalog,
    ProductCategory,
    Storage,
)


class ProductDao:
    """Session-first примітиви над одиницями ТМЦ: сесія аргументом, БЕЗ commit —
    щоб перепроводка руху (revert -> зміни -> apply) виконувалась однією
    транзакцією.

    Легасі-аналоги в `dao_legacy.ProductDAO` відкривають власну сесію й комітять
    усередині, тому в транзакційному шляху редагування непридатні: помилка на
    середині лишила б залишки в розірваному стані.
    """

    @staticmethod
    def get_by_ids(session: Session, ids: List[int], *, with_catalog: bool = True) -> Sequence[Product]:
        """Одиниці за списком id. `is_deleted` НЕ фільтрується: у русі можуть
        бути списані/продані одиниці (напр. склад повернення продажу)."""
        if not ids:
            return []
        statement = select(Product).where(Product.id.in_(ids))
        if with_catalog:
            statement = statement.options(joinedload(Product.product_catalog))
        return session.exec(statement).unique().all()

    @staticmethod
    def soft_delete(session: Session, ids: List[int]) -> None:
        for product in ProductDao.get_by_ids(session, ids, with_catalog=False):
            product.is_deleted = True
            session.add(product)

    @staticmethod
    def restore(session: Session, ids: List[int]) -> None:
        for product in ProductDao.get_by_ids(session, ids, with_catalog=False):
            product.is_deleted = False
            session.add(product)

    @staticmethod
    def relocate(session: Session, ids: List[int], owner_id: int, storage_id: int) -> None:
        for product in ProductDao.get_by_ids(session, ids, with_catalog=False):
            product.id_owner = owner_id
            product.id_storage = storage_id
            session.add(product)

    @staticmethod
    def relocate_storage(session: Session, ids: List[int], storage_id: int) -> None:
        """Змінює лише місце. Для повернення з площадки/відділу (`RETURN`), де
        кожна одиниця зберігає свого власника."""
        for product in ProductDao.get_by_ids(session, ids, with_catalog=False):
            product.id_storage = storage_id
            session.add(product)

    @staticmethod
    def apply_issue_relocation(
        session: Session, units: Sequence[Product], owner_id: int, storage_id: int
    ) -> None:
        """Ефект видачі на площадку/відділ/клієнта: витратний (неунікальний) ТМЦ
        списується на місці, унікальний (серійний) — переїжджає на призначення.
        Та сама бізнес-логіка, що в `dao_legacy.ProductDAO.apply_issue_relocation`."""
        write_off_ids = [
            unit.id for unit in units if unit.product_catalog is not None and not unit.product_catalog.uniq
        ]
        movable_ids = [unit.id for unit in units if unit.id not in write_off_ids]
        if write_off_ids:
            ProductDao.soft_delete(session, write_off_ids)
        if movable_ids:
            ProductDao.relocate(session, movable_ids, owner_id, storage_id)

    @staticmethod
    def set_serial_numbers(session: Session, serials: Dict[int, str]) -> None:
        if not serials:
            return
        for product in ProductDao.get_by_ids(session, list(serials), with_catalog=False):
            product.serial_number = serials[product.id]
            session.add(product)

    @staticmethod
    def split(session: Session, parent_id: int, amount: float) -> Product:
        """Відділяє від подільної одиниці частину `amount`: створює дочірню
        одиницю (`id_parent`) у тому ж місці й зменшує залишок батька.

        ValueError — якщо батька немає або обсяг поза межами (1..count-1).
        """
        parent: Optional[Product] = session.get(Product, parent_id)
        if parent is None:
            raise ValueError(f"Одиницю №{parent_id} не знайдено!")
        if amount < 1 or amount >= parent.count:
            raise ValueError(
                f"Некоректний обсяг відділення для одиниці №{parent_id}: {amount} (залишок {parent.count})!"
            )

        child = Product(
            serial_number=parent.serial_number,
            id_product_catalog=parent.id_product_catalog,
            id_storage=parent.id_storage,
            id_owner=parent.id_owner,
            id_parent=parent.id,
            count=amount,
            is_deleted=parent.is_deleted,
        )
        parent.count -= amount
        session.add(parent)
        session.add(child)
        session.flush()
        child.product_catalog = parent.product_catalog
        return child

    @staticmethod
    def merge_child_into_parent(session: Session, child: Product) -> bool:
        """Зливає осколок назад у батька (`parent.count += child.count`, осколок
        видаляється). Викликається, коли одиницю-осколок прибрали зі складу
        руху, що її й породив, — інакше редагування плодить сміттєві одиниці.

        False (осколок лишається самостійною одиницею), якщо батька немає, він
        видалений або лежить в іншому місці — зливати в такому разі не можна:
        це змінило б залишок у чужій точці зберігання.
        """
        if child.id_parent is None:
            return False
        parent: Optional[Product] = session.get(Product, child.id_parent)
        if parent is None or parent.is_deleted:
            return False
        if parent.id_storage != child.id_storage or parent.id_owner != child.id_owner:
            return False

        parent.count += child.count
        session.add(parent)
        session.delete(child)
        return True

    @staticmethod
    def get_by_id_with_relationships(session: Session, id: int) -> Optional[Product]:
        """Одиниця ТМЦ з підвантаженими каталогом/місцем/власником — для детальної
        сторінки одиниці. Не фільтрує is_deleted."""
        statement = (
            select(Product)
            .options(
                joinedload(Product.product_catalog),
                joinedload(Product.storage),
                joinedload(Product.owner),
            )
            .where(Product.id == id)
        )
        return session.exec(statement).one_or_none()

    @staticmethod
    def get_acquisition_cost(session: Session, product_id: int) -> Optional[float]:
        """ПОВНА вартість одиниці на момент постачання — з кореневої (надісланої)
        одиниці."""
        product = session.get(Product, product_id)
        if product is None:
            return None

        root = product
        seen: set[int] = set()
        while root.id_parent is not None and root.id not in seen:
            seen.add(root.id)
            parent = session.get(Product, root.id_parent)
            if parent is None:
                break
            root = parent

        if root.price is not None:
            return round(root.price, 2)

        base = session.exec(
            select(MovementProductsCatalog.price)
            .join(
                MovementProducts,
                MovementProducts.id_movement_product == MovementProductsCatalog.id,
            )
            .join(Movement, Movement.id == MovementProductsCatalog.id_movement)
            .where(MovementProducts.id_product == root.id)
            .where(Movement.type.in_([MovementsType.ADMISSION, MovementsType.POSTING]))
            .order_by(MovementProductsCatalog.id)
            .limit(1)
        ).first()
        if base is None:
            return None
        return round(base, 2)

    @staticmethod
    def get_available_on_warehouses_by_catalog(
        session: Session, catalog_id: int, include_ids: Optional[List[int]] = None
    ) -> List[Product]:
        """Одиниці ТМЦ заданої позиції каталогу, що зараз активно лежать на складах
        (StorageType.WAREHOUSE, Product.is_deleted == False), для вибору конкретного
        ТМЦ у заявці."""
        warehouse_cond = and_(
            Product.is_deleted == False,
            Storage.is_deleted == False,
            Storage.type == StorageType.WAREHOUSE,
        )
        if include_ids:
            cond = or_(warehouse_cond, Product.id.in_(include_ids))
        else:
            cond = warehouse_cond

        statement = (
            select(Product)
            .options(
                joinedload(Product.product_catalog),
                joinedload(Product.storage),
                joinedload(Product.owner),
            )
            .join(Storage, Storage.id == Product.id_storage)
            .where(Product.id_product_catalog == catalog_id)
            .where(cond)
            .order_by(Product.id.asc())
        )
        return list(session.exec(statement).all())

    @staticmethod
    def get_filtered_paginated_by_owner_storage(
        session: Session,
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
        """Порція доступного ТМЦ для діалогу вибору (нескінченний скрол)."""
        statement = (
            select(Product)
            .join(ProductCatalog, Product.id_product_catalog == ProductCatalog.id)
            .options(joinedload(Product.product_catalog))
            .where(Product.id_storage == storage_id)
            .where(Product.is_deleted == False)
        )
        if owner_id != -1:
            statement = statement.where(Product.id_owner == owner_id)
        if exclude_ids:
            statement = statement.where(Product.id.not_in(exclude_ids))
        if catalog_id != -1:
            statement = statement.where(Product.id_product_catalog == catalog_id)
        if category_id != -1:
            statement = statement.where(
                ProductCatalog.id_category.in_(
                    ProductCategoryDao.get_self_and_descendant_ids(category_id, session)
                )
            )
        if min_remaining is not None:
            statement = statement.where(Product.count >= min_remaining)
        if fullness == "full":
            statement = statement.where(
                or_(
                    Product.count == ProductCatalog.capacity,
                    ProductCatalog.no_fixed_capacity == True,
                )
            )
        elif fullness == "partial":
            statement = statement.where(
                and_(
                    Product.count < ProductCatalog.capacity,
                    ProductCatalog.no_fixed_capacity == False,
                )
            )
        if accounting == "included":
            statement = statement.where(Product.excluded_from_accounting == False)
        elif accounting == "excluded":
            statement = statement.where(Product.excluded_from_accounting == True)
        if search:
            term = search.strip()
            if term:
                like = f"%{term.lower()}%"
                conditions = [
                    func.lower(ProductCatalog.title).like(like),
                    func.lower(func.coalesce(Product.serial_number, "")).like(like),
                ]
                if term.isdigit():
                    conditions.append(Product.id == int(term))
                statement = statement.where(or_(*conditions))

        statement = statement.order_by(Product.id).offset(offset).limit(limit + 1)
        products = list(session.exec(statement).all())
        has_more = len(products) > limit
        if has_more:
            products = products[:limit]
        return products, has_more

    @staticmethod
    def get_categories_by_owner_storage(
        session: Session,
        owner_id: int,
        storage_id: int,
        exclude_ids: Optional[List[int]] = None,
    ) -> List[Tuple[int, str]]:
        """Перелік категорій (id, назва з відступом для дочірніх), у яких є
        доступні одиниці на вказаному місці/власнику."""
        statement = (
            select(ProductCategory.id)
            .join(ProductCatalog, ProductCatalog.id_category == ProductCategory.id)
            .join(Product, Product.id_product_catalog == ProductCatalog.id)
            .where(Product.id_storage == storage_id)
            .where(Product.is_deleted == False)
        )
        if owner_id != -1:
            statement = statement.where(Product.id_owner == owner_id)
        if exclude_ids:
            statement = statement.where(Product.id.not_in(exclude_ids))
        statement = statement.distinct()

        available_ids = set(session.exec(statement).all())
        tree_with_depth = ProductCategoryDao.get_all_ordered_for_tree_with_depth(session)

        parent_by_id = {c.id: c.id_parent for c, _depth in tree_with_depth}
        visible_ids = set(available_ids)
        for cid in available_ids:
            parent_id = parent_by_id.get(cid)
            visited: set[int] = {cid}
            while parent_id is not None and parent_id not in visited:
                visited.add(parent_id)
                visible_ids.add(parent_id)
                parent_id = parent_by_id.get(parent_id)

        return [
            (c.id, c.title if depth == 0 else f"{'— ' * depth}{c.title}")
            for c, depth in tree_with_depth
            if c.id in visible_ids
        ]

    @staticmethod
    def get_catalog_options_by_owner_storage(
        session: Session,
        owner_id: int,
        storage_id: int,
        category_id: int = -1,
        exclude_ids: Optional[List[int]] = None,
    ) -> List[Tuple[int, str]]:
        """Перелік позицій каталогу (id, назва), у яких є доступні одиниці на
        вказаному місці/власнику."""
        statement = (
            select(ProductCatalog.id, ProductCatalog.title)
            .join(Product, Product.id_product_catalog == ProductCatalog.id)
            .where(Product.id_storage == storage_id)
            .where(Product.is_deleted == False)
        )
        if owner_id != -1:
            statement = statement.where(Product.id_owner == owner_id)
        if exclude_ids:
            statement = statement.where(Product.id.not_in(exclude_ids))
        if category_id != -1:
            statement = statement.where(
                ProductCatalog.id_category.in_(
                    ProductCategoryDao.get_self_and_descendant_ids(category_id, session)
                )
            )
        statement = statement.distinct().order_by(ProductCatalog.title)
        return [(row[0], row[1]) for row in session.exec(statement).all()]

    @staticmethod
    def get_units_for_mass_select(
        session: Session,
        owner_id: int,
        storage_id: int,
        catalog_id: int,
        exclude_ids: List[int],
        full_only: bool,
        capacity: float,
        limit: int,
        no_fixed: bool = False,
    ) -> List[Product]:
        """До `limit` доступних одиниць позиції каталогу для масового вибору за
        кількістю штук."""
        if limit <= 0:
            return []
        statement = (
            select(Product)
            .options(joinedload(Product.product_catalog))
            .where(Product.id_storage == storage_id)
            .where(Product.is_deleted == False)
            .where(Product.id_product_catalog == catalog_id)
        )
        if owner_id != -1:
            statement = statement.where(Product.id_owner == owner_id)
        if exclude_ids:
            statement = statement.where(Product.id.not_in(exclude_ids))
        if full_only and not no_fixed:
            statement = statement.where(Product.count == capacity)
        statement = statement.order_by(Product.id).limit(limit)
        return list(session.exec(statement).all())

    @staticmethod
    def get_units_for_measure(
        session: Session,
        owner_id: int,
        storage_id: int,
        catalog_id: int,
        exclude_ids: List[int],
        limit: int = 500,
    ) -> List[Product]:
        """Доступні одиниці позиції каталогу для жадібного набору за мірою
        (за спаданням залишку count)."""
        statement = (
            select(Product)
            .options(joinedload(Product.product_catalog))
            .where(Product.id_storage == storage_id)
            .where(Product.is_deleted == False)
            .where(Product.id_product_catalog == catalog_id)
        )
        if owner_id != -1:
            statement = statement.where(Product.id_owner == owner_id)
        if exclude_ids:
            statement = statement.where(Product.id.not_in(exclude_ids))
        statement = statement.order_by(Product.count.desc()).limit(limit)
        return list(session.exec(statement).all())

    @staticmethod
    def get_stock_totals_by_owner_storage(
        session: Session,
        owner_id: int,
        storage_id: int,
        catalog_id: int,
        exclude_ids: List[int],
    ) -> Tuple[int, int]:
        """Загальна кількість доступного ТМЦ позиції каталогу на місці/власнику."""
        statement = (
            select(func.count(Product.id), func.coalesce(func.sum(Product.count), 0))
            .where(Product.id_storage == storage_id)
            .where(Product.id_product_catalog == catalog_id)
            .where(Product.is_deleted == False)
        )
        if owner_id != -1:
            statement = statement.where(Product.id_owner == owner_id)
        if exclude_ids:
            statement = statement.where(Product.id.not_in(exclude_ids))
        units_count, measure_sum = session.exec(statement).one()
        return int(units_count), int(measure_sum)

    @staticmethod
    def set_excluded_flags(session: Session, mapping: Dict[int, bool]) -> None:
        """Виставляє Product.excluded_from_accounting за словником {unit_id: flag}."""
        if not mapping:
            return
        statement = select(Product).where(Product.id.in_(mapping.keys()))
        for product in session.exec(statement).all():
            product.excluded_from_accounting = mapping[product.id]
            session.add(product)

    @staticmethod
    def apply_excluded_flags_for_movement(
        session: Session, movement_id: int, excluded_by_id: Dict[int, bool]
    ) -> None:
        """Виставляє excluded_from_accounting на підсумкових одиницях руху."""
        if not excluded_by_id:
            return
        statement = (
            select(Product)
            .join(
                MovementProducts,
                MovementProducts.id_product == Product.id,
            )
            .join(
                MovementProductsCatalog,
                MovementProducts.id_movement_product == MovementProductsCatalog.id,
            )
            .where(MovementProductsCatalog.id_movement == movement_id)
            .distinct()
        )
        for product in session.exec(statement).all():
            if product.id in excluded_by_id:
                value = excluded_by_id[product.id]
            elif product.id_parent is not None and product.id_parent in excluded_by_id:
                value = excluded_by_id[product.id_parent]
            else:
                value = False
            product.excluded_from_accounting = value
            session.add(product)
