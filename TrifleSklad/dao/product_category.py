from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import joinedload
from sqlmodel import Session, func, select

from TrifleSklad.models import ProductCatalog, ProductCategory


class ProductCategoryDao:
    @staticmethod
    def get_all(session: Session, with_del: bool = False) -> Sequence[ProductCategory]:
        statement = select(ProductCategory)
        if not with_del:
            statement = statement.where(ProductCategory.is_deleted == False)
        return session.exec(statement).all()

    @staticmethod
    def get_by_id(id: int, session: Session, with_del: bool = False) -> Optional[ProductCategory]:
        statement = select(ProductCategory).options(joinedload(ProductCategory.products)).where(ProductCategory.id == id)
        if not with_del:
            statement = statement.where(ProductCategory.is_deleted == False)
        return session.exec(statement).unique().one_or_none()

    @staticmethod
    def exists_by_title(
        title: str,
        id_parent: Optional[int],
        session: Session,
        exclude_id: Optional[int] = None,
    ) -> bool:
        """Перевіряє дубль назви лише серед сусідів (спільний id_parent)."""
        statement = select(ProductCategory).where(ProductCategory.title == title).where(ProductCategory.is_deleted == False)
        if id_parent is None:
            statement = statement.where(ProductCategory.id_parent.is_(None))
        else:
            statement = statement.where(ProductCategory.id_parent == id_parent)
        if exclude_id is not None:
            statement = statement.where(ProductCategory.id != exclude_id)
        return session.exec(statement).first() is not None

    @staticmethod
    def count_children(category_id: int, session: Session) -> int:
        statement = (
            select(func.count(ProductCategory.id))
            .where(ProductCategory.id_parent == category_id)
            .where(ProductCategory.is_deleted == False)
        )
        return int(session.exec(statement).one() or 0)

    @staticmethod
    def count_direct_products(category_id: int, session: Session) -> int:
        statement = (
            select(func.count(ProductCatalog.id))
            .where(ProductCatalog.id_category == category_id)
            .where(ProductCatalog.is_deleted == False)
        )
        return int(session.exec(statement).one() or 0)

    @staticmethod
    def get_direct_product_counts(session: Session) -> Dict[int, int]:
        """Кількість живих позицій каталогу безпосередньо в кожній категорії."""
        rows = session.exec(
            select(ProductCatalog.id_category, func.count(ProductCatalog.id))
            .where(ProductCatalog.is_deleted == False)
            .where(ProductCatalog.id_category.is_not(None))
            .group_by(ProductCatalog.id_category)
        ).all()
        return {int(cat_id): int(cnt) for cat_id, cnt in rows if cat_id is not None}

    @staticmethod
    def has_children(category_id: int, session: Session) -> bool:
        return ProductCategoryDao.count_children(category_id, session) > 0

    @staticmethod
    def get_children(category_id: int, session: Session) -> Sequence[ProductCategory]:
        statement = (
            select(ProductCategory)
            .where(ProductCategory.id_parent == category_id)
            .where(ProductCategory.is_deleted == False)
            .order_by(ProductCategory.title)
        )
        return session.exec(statement).all()

    @staticmethod
    def get_descendant_ids(category_id: int, session: Session) -> List[int]:
        """Усі id живих нащадків категорії на довільну глибину (без самої категорії)."""
        rows = session.exec(
            select(ProductCategory.id, ProductCategory.id_parent).where(ProductCategory.is_deleted == False)
        ).all()
        children_by_parent: Dict[int, List[int]] = {}
        for cid, pid in rows:
            if pid is not None:
                children_by_parent.setdefault(pid, []).append(cid)

        result: List[int] = []
        visited = {category_id}
        stack = list(children_by_parent.get(category_id, []))
        while stack:
            current = stack.pop()
            if current in visited:
                continue
            visited.add(current)
            result.append(current)
            stack.extend(children_by_parent.get(current, []))
        return result

    @staticmethod
    def get_self_and_descendant_ids(category_id: int, session: Session) -> List[int]:
        """[category_id] + id усіх живих нащадків на довільну глибину."""
        return [category_id] + ProductCategoryDao.get_descendant_ids(category_id, session)

    @staticmethod
    def get_ancestor_path(category_id: int, session: Session) -> List[ProductCategory]:
        """Ланцюжок предків від кореня до безпосереднього батька (без самої категорії)."""
        categories = {c.id: c for c in ProductCategoryDao.get_all(session, with_del=True)}
        current = categories.get(category_id)
        if current is None:
            return []
        path: List[ProductCategory] = []
        visited = {category_id}
        pid = current.id_parent
        while pid is not None and pid not in visited:
            visited.add(pid)
            parent = categories.get(pid)
            if parent is None:
                break
            path.append(parent)
            pid = parent.id_parent
        path.reverse()
        return path

    @staticmethod
    def get_all_ordered_for_tree_with_depth(session: Session) -> List[Tuple[ProductCategory, int]]:
        """Живі категорії в порядку DFS-обходу дерева довільної глибини:
        батько (алфавітно), одразу за ним — усі його нащадки (алфавітно)
        разом із рівнем вкладеності (0 для кореневих)."""
        categories = list(ProductCategoryDao.get_all(session))
        by_id = {c.id: c for c in categories}
        children_by_parent: Dict[Optional[int], List[ProductCategory]] = {}
        for c in categories:
            # Якщо батько видалений або відсутній — трактуємо як кореневий, щоб не загубити вузол.
            pid = c.id_parent if c.id_parent in by_id else None
            children_by_parent.setdefault(pid, []).append(c)
        for children in children_by_parent.values():
            children.sort(key=lambda c: c.title.lower())

        result: List[Tuple[ProductCategory, int]] = []
        visited: set[int] = set()

        def _walk(parent_id: Optional[int], depth: int) -> None:
            for node in children_by_parent.get(parent_id, []):
                if node.id in visited:
                    continue
                visited.add(node.id)
                result.append((node, depth))
                _walk(node.id, depth + 1)

        _walk(None, 0)
        # Страховка від ізольованих циклів у БД, якщо колись з'являться.
        for c in sorted(categories, key=lambda item: item.title.lower()):
            if c.id not in visited:
                visited.add(c.id)
                result.append((c, 0))
                _walk(c.id, 1)
        return result

    @staticmethod
    def get_all_ordered_for_tree(session: Session) -> List[ProductCategory]:
        """Живі категорії в порядку DFS-обходу дерева довільної глибини."""
        return [c for c, _depth in ProductCategoryDao.get_all_ordered_for_tree_with_depth(session)]

    @staticmethod
    def get_hierarchy_options(session: Session, exclude_id: Optional[int] = None) -> List[Tuple[str, str]]:
        """(id, назва) для категорій із відступом пропорційно глибині ("— " * depth).
        Якщо передано exclude_id — виключає саму категорію та все її піддерево."""
        excluded: set[int] = set()
        if exclude_id is not None:
            excluded = set(ProductCategoryDao.get_self_and_descendant_ids(exclude_id, session))
        return [
            (str(c.id), c.title if depth == 0 else f"{'— ' * depth}{c.title}")
            for c, depth in ProductCategoryDao.get_all_ordered_for_tree_with_depth(session)
            if c.id not in excluded
        ]

    @staticmethod
    def get_parent_options(session: Session, exclude_id: Optional[int] = None) -> List[Tuple[str, str]]:
        """Доступні батьківські категорії (будь-яка жива категорія, крім самої себе та її нащадків)."""
        return ProductCategoryDao.get_hierarchy_options(session, exclude_id=exclude_id)

    @staticmethod
    def get_top_level_options(session: Session, exclude_id: Optional[int] = None) -> List[Tuple[str, str]]:
        return ProductCategoryDao.get_parent_options(session, exclude_id=exclude_id)

    @staticmethod
    def add_one(item: ProductCategory, session: Session) -> ProductCategory:
        session.add(item)
        return item

    @staticmethod
    def edit_one(item: ProductCategory, session: Session) -> ProductCategory:
        return session.merge(item)
