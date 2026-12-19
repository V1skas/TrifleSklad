from typing import Dict, List, Optional, Sequence, Tuple

import reflex as rx

from TrifleSklad.audit import record_action
from TrifleSklad.audit.actions.category import CategoryCreated, CategoryDeleted, CategoryUpdated
from TrifleSklad.dao.product_category import ProductCategoryDao
from TrifleSklad.models import ProductCategory
from TrifleSklad.services._catalog_helpers import format_reasons_message
from TrifleSklad.services.catalog_dto import CategoryTreeNode
from TrifleSklad.services.errors import ServiceError


class ProductCategoryService:
    def get_list_items(self) -> Sequence[ProductCategory]:
        try:
            with rx.session() as session:
                items = ProductCategoryDao.get_all_ordered_for_tree(session)
                session.expunge_all()
                return items
        except Exception as e:
            print(f"[ProductCategoryService][get_list_items][ERROR] {e}")
            raise

    def get_list_items_with_depth(self) -> List[Tuple[ProductCategory, int]]:
        try:
            with rx.session() as session:
                items = ProductCategoryDao.get_all_ordered_for_tree_with_depth(session)
                session.expunge_all()
                return items
        except Exception as e:
            print(f"[ProductCategoryService][get_list_items_with_depth][ERROR] {e}")
            raise

    def get_tree_with_counts(self) -> List[CategoryTreeNode]:
        """Повертає дерево категорій у DFS-порядку з лічильниками позицій
        (прямих і сумарно по піддереву) та прапорцем наявності дітей."""
        try:
            with rx.session() as session:
                ordered = ProductCategoryDao.get_all_ordered_for_tree_with_depth(session)
                direct_counts = ProductCategoryDao.get_direct_product_counts(session)

                alive_ids = {c.id for c, _ in ordered}
                children_by_parent: Dict[Optional[int], List[int]] = {}
                for c, _depth in ordered:
                    pid = c.id_parent if c.id_parent in alive_ids else None
                    children_by_parent.setdefault(pid, []).append(c.id)

                subtree_memo: Dict[int, int] = {}

                def _subtree_count(cid: int, visiting: set[int]) -> int:
                    if cid in subtree_memo:
                        return subtree_memo[cid]
                    if cid in visiting:
                        return 0
                    visiting.add(cid)
                    total = direct_counts.get(cid, 0)
                    for child_id in children_by_parent.get(cid, []):
                        total += _subtree_count(child_id, visiting)
                    visiting.remove(cid)
                    subtree_memo[cid] = total
                    return total

                path_stack: List[str] = []
                nodes: List[CategoryTreeNode] = []
                for cat, depth in ordered:
                    while len(path_stack) > depth:
                        path_stack.pop()
                    path_stack.append(cat.title)
                    child_ids = children_by_parent.get(cat.id, [])
                    direct_cnt = direct_counts.get(cat.id, 0)
                    subtree_cnt = _subtree_count(cat.id, set())
                    nodes.append(
                        CategoryTreeNode(
                            id=cat.id,
                            id_str=str(cat.id),
                            title=cat.title,
                            description=cat.description or "",
                            id_parent=cat.id_parent if cat.id_parent in alive_ids else None,
                            depth=depth,
                            indent_px=f"{min(depth, 4) * 12}px",
                            has_children=len(child_ids) > 0,
                            direct_products_count=direct_cnt,
                            subtree_products_count=subtree_cnt,
                            full_path=" / ".join(path_stack),
                        )
                    )
                return nodes
        except Exception as e:
            print(f"[ProductCategoryService][get_tree_with_counts][ERROR] {e}")
            raise

    def get_descendant_ids(self, category_id: int) -> List[int]:
        try:
            with rx.session() as session:
                return ProductCategoryDao.get_descendant_ids(category_id, session)
        except Exception as e:
            print(f"[ProductCategoryService][get_descendant_ids][ERROR] {e}")
            raise

    def get_self_and_descendant_ids(self, category_id: int) -> List[int]:
        try:
            with rx.session() as session:
                return ProductCategoryDao.get_self_and_descendant_ids(category_id, session)
        except Exception as e:
            print(f"[ProductCategoryService][get_self_and_descendant_ids][ERROR] {e}")
            raise

    def get_breadcrumb_nodes(self, category_id: int) -> List[Tuple[str, str]]:
        """Ланцюжок [(id_str, title), ...] від кореня до переданої категорії включно."""
        try:
            with rx.session() as session:
                current = ProductCategoryDao.get_by_id(category_id, session)
                if current is None:
                    return []
                ancestors = ProductCategoryDao.get_ancestor_path(category_id, session)
                chain = [(str(a.id), a.title) for a in ancestors if not a.is_deleted]
                chain.append((str(current.id), current.title))
                return chain
        except Exception as e:
            print(f"[ProductCategoryService][get_breadcrumb_nodes][ERROR] {e}")
            raise

    def get_by_id(self, id: int) -> Optional[ProductCategory]:
        try:
            with rx.session() as session:
                item = ProductCategoryDao.get_by_id(id, session)
                if item is not None:
                    session.expunge(item)
                return item
        except Exception as e:
            print(f"[ProductCategoryService][get_by_id][ERROR] {e}")
            raise

    def get_parent_options(self, exclude_id: Optional[int] = None) -> List[Tuple[str, str]]:
        try:
            with rx.session() as session:
                return ProductCategoryDao.get_parent_options(session, exclude_id=exclude_id)
        except Exception as e:
            print(f"[ProductCategoryService][get_parent_options][ERROR] {e}")
            raise

    def get_top_level_options(self, exclude_id: Optional[int] = None):
        return self.get_parent_options(exclude_id=exclude_id)

    def get_hierarchy_options(self):
        try:
            with rx.session() as session:
                return ProductCategoryDao.get_hierarchy_options(session)
        except Exception as e:
            print(f"[ProductCategoryService][get_hierarchy_options][ERROR] {e}")
            raise

    def get_ancestor_path(self, category_id: int) -> List[ProductCategory]:
        try:
            with rx.session() as session:
                path = ProductCategoryDao.get_ancestor_path(category_id, session)
                session.expunge_all()
                return path
        except Exception as e:
            print(f"[ProductCategoryService][get_ancestor_path][ERROR] {e}")
            raise

    def get_children(self, category_id: int) -> Sequence[ProductCategory]:
        try:
            with rx.session() as session:
                items = ProductCategoryDao.get_children(category_id, session)
                session.expunge_all()
                return items
        except Exception as e:
            print(f"[ProductCategoryService][get_children][ERROR] {e}")
            raise

    def _validate_parent(self, session, item: ProductCategory) -> None:
        if item.id_parent is None:
            return
        if item.id is not None and item.id_parent == item.id:
            raise ServiceError("Категорія не може бути батьківською для самої себе!")
        parent = ProductCategoryDao.get_by_id(item.id_parent, session)
        if parent is None:
            raise ServiceError("Батьківську категорію не знайдено!")
        if item.id is not None and item.id_parent in ProductCategoryDao.get_descendant_ids(item.id, session):
            raise ServiceError("Неможливо обрати дочірню категорію як батьківську!")

    @staticmethod
    def _delete_block_reason(category_id: int, session) -> str:
        reasons: List[str] = []
        sub_cnt = ProductCategoryDao.count_children(category_id, session)
        if sub_cnt > 0:
            reasons.append(f"дочірніх підкатегорій — {sub_cnt}")
        prod_cnt = ProductCategoryDao.count_direct_products(category_id, session)
        if prod_cnt > 0:
            reasons.append(f"позицій ТМЦ у категорії — {prod_cnt}")
        return format_reasons_message("Неможливо видалити категорію", reasons)

    def can_delete(self, category_id: int) -> Tuple[bool, str]:
        try:
            with rx.session() as session:
                item = ProductCategoryDao.get_by_id(category_id, session)
                if item is None:
                    return False, "Категорію не знайдено."
                reason = self._delete_block_reason(category_id, session)
                return (reason == "", reason)
        except Exception as e:
            print(f"[ProductCategoryService][can_delete][ERROR] {e}")
            raise

    def add_one(self, item: ProductCategory, actor_login: str) -> ProductCategory:
        try:
            with rx.session() as session:
                self._validate_parent(session, item)
                if ProductCategoryDao.exists_by_title(item.title, item.id_parent, session):
                    raise ServiceError("Категорія з такою назвою вже існує на цьому рівні!")
                ProductCategoryDao.add_one(item, session)
                session.flush()
                record_action(session, actor_login, item.id, CategoryCreated.for_create(item, session))
                session.commit()
                session.refresh(item)
                session.expunge(item)
                return item
        except ServiceError:
            raise
        except Exception as e:
            print(f"[ProductCategoryService][add_one][ERROR] {e}")
            raise

    def edit_one(self, item: ProductCategory, actor_login: str) -> ProductCategory:
        try:
            with rx.session() as session:
                self._validate_parent(session, item)
                if ProductCategoryDao.exists_by_title(item.title, item.id_parent, session, exclude_id=item.id):
                    raise ServiceError("Категорія з такою назвою вже існує на цьому рівні!")
                old_snapshot = CategoryUpdated.snapshot(ProductCategoryDao.get_by_id(item.id, session))
                merged = ProductCategoryDao.edit_one(item, session)
                record_action(
                    session, actor_login, item.id, CategoryUpdated.from_diff(old_snapshot, merged, session)
                )
                session.commit()
                session.refresh(merged)
                session.expunge(merged)
                return merged
        except ServiceError:
            raise
        except Exception as e:
            print(f"[ProductCategoryService][edit_one][ERROR] {e}")
            raise

    def delete_one(self, id: int, actor_login: str) -> bool:
        try:
            with rx.session() as session:
                item = ProductCategoryDao.get_by_id(id, session)
                if item is None:
                    return False
                reason = self._delete_block_reason(id, session)
                if reason:
                    raise ServiceError(reason)
                item.is_deleted = True
                ProductCategoryDao.edit_one(item, session)
                record_action(session, actor_login, id, CategoryDeleted.for_delete(item, session))
                session.commit()
                return True
        except ServiceError:
            raise
        except Exception as e:
            print(f"[ProductCategoryService][delete_one][ERROR] {e}")
            return False
