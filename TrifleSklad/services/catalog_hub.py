from typing import Dict, List, Set, Tuple

import reflex as rx
from sqlalchemy import exists, func, or_, select as sa_select
from sqlmodel import col, select

from TrifleSklad import routes
from TrifleSklad.actions import Action as SystemAction
from TrifleSklad.declared import MovementsStatus, StorageType, storage_type_list
from TrifleSklad.models import (
    ClientIssue,
    Movement,
    NDSRate,
    Owner,
    PaymentType,
    Product,
    ProductCatalog,
    ProductCategory,
    Storage,
    Supplier,
)
from TrifleSklad.services._catalog_helpers import like_ci, normalize_search
from TrifleSklad.services.catalog_dto import (
    AttentionProductRow,
    CatalogSearchGroup,
    CatalogSearchHit,
)


class CatalogHubService:
    """Сервіс живого хаба /catalog та агрегованих лічильників бокового меню."""

    def get_overview_counts(self, allowed_actions: Set[str]) -> Dict[str, int]:
        """Рахує кількість живих записів лише для дозволених користувачу підрозділів."""
        counts: Dict[str, int] = {}
        try:
            with rx.session() as session:
                if SystemAction.PRODUCTS_LIST in allowed_actions:
                    counts["products"] = int(
                        session.exec(
                            select(func.count(col(ProductCatalog.id))).where(
                                col(ProductCatalog.is_deleted) == False
                            )
                        ).one()
                        or 0
                    )
                if SystemAction.CATEGORIES_LIST in allowed_actions:
                    counts["categories"] = int(
                        session.exec(
                            select(func.count(col(ProductCategory.id))).where(
                                col(ProductCategory.is_deleted) == False
                            )
                        ).one()
                        or 0
                    )
                if SystemAction.OWNERS_LIST in allowed_actions:
                    counts["owners"] = int(
                        session.exec(
                            select(func.count(col(Owner.id))).where(
                                col(Owner.is_deleted) == False
                            )
                        ).one()
                        or 0
                    )
                if SystemAction.STORAGE_LIST in allowed_actions:
                    counts["storages"] = int(
                        session.exec(
                            select(func.count(col(Storage.id)))
                            .where(col(Storage.is_deleted) == False)
                            .where(col(Storage.type) != StorageType.CLIENT)
                        ).one()
                        or 0
                    )
                if SystemAction.CLIENT_LIST in allowed_actions:
                    counts["clients"] = int(
                        session.exec(
                            select(func.count(col(Storage.id)))
                            .where(col(Storage.is_deleted) == False)
                            .where(col(Storage.type) == StorageType.CLIENT)
                        ).one()
                        or 0
                    )
                if SystemAction.SUPPLIERS_LIST in allowed_actions:
                    counts["suppliers"] = int(
                        session.exec(
                            select(func.count(col(Supplier.id))).where(
                                col(Supplier.is_deleted) == False
                            )
                        ).one()
                        or 0
                    )
                if SystemAction.PAYMENT_TYPE_LIST in allowed_actions:
                    counts["payment_types"] = int(
                        session.exec(
                            select(func.count(col(PaymentType.id))).where(
                                col(PaymentType.is_deleted) == False
                            )
                        ).one()
                        or 0
                    )
                if SystemAction.NDS_RATES_LIST in allowed_actions:
                    counts["nds_rates"] = int(
                        session.exec(
                            select(func.count(col(NDSRate.id))).where(
                                col(NDSRate.is_deleted) == False
                            )
                        ).one()
                        or 0
                    )
            return counts
        except Exception as e:
            print(f"[CatalogHubService][get_overview_counts][ERROR] {e}")
            raise

    def get_attention_summary(
        self, allowed_actions: Set[str], limit: int = 8
    ) -> Tuple[List[AttentionProductRow], int, int]:
        """Позиції з нульовим залишком + кількість активних одиниць поза бухобліком."""
        if SystemAction.PRODUCTS_LIST not in allowed_actions:
            return [], 0, 0

        try:
            with rx.session() as session:
                has_stock_subq = exists(
                    select(col(Product.id))
                    .where(col(Product.id_product_catalog) == col(ProductCatalog.id))
                    .where(col(Product.is_deleted) == False)
                    .where(col(Product.count) > 0)
                )
                zero_total = int(
                    session.exec(
                        select(func.count(col(ProductCatalog.id)))
                        .where(col(ProductCatalog.is_deleted) == False)
                        .where(~has_stock_subq)
                    ).one()
                    or 0
                )
                rows = session.exec(
                    select(
                        col(ProductCatalog.id),
                        col(ProductCatalog.title),
                        col(ProductCatalog.unit),
                        col(ProductCategory.title),
                    )
                    .join(
                        ProductCategory,
                        col(ProductCategory.id) == col(ProductCatalog.id_category),
                        isouter=True,
                    )
                    .where(col(ProductCatalog.is_deleted) == False)
                    .where(~has_stock_subq)
                    .order_by(col(ProductCatalog.title).asc())
                    .limit(limit)
                ).all()
                zero_items = [
                    AttentionProductRow(
                        id=pid,
                        title=title,
                        category_title=cat_title or "—",
                        unit=unit or "",
                        url=f"{routes.CATALOG_PRODUCTS_VIEW_ID}{pid}",
                    )
                    for pid, title, unit, cat_title in rows
                ]
                excluded_units_count = int(
                    session.exec(
                        select(func.count(col(Product.id)))
                        .where(col(Product.is_deleted) == False)
                        .where(col(Product.excluded_from_accounting) == True)
                    ).one()
                    or 0
                )
                return zero_items, zero_total, excluded_units_count
        except Exception as e:
            print(f"[CatalogHubService][get_attention_summary][ERROR] {e}")
            raise

    def global_search(
        self, query: str, allowed_actions: Set[str], limit: int = 5
    ) -> List[CatalogSearchGroup]:
        """Наскрізний пошук по каталогу з урахуванням прав доступу користувача."""
        term = normalize_search(query)
        if len(term) < 2:
            return []

        groups: List[CatalogSearchGroup] = []
        try:
            with rx.session() as session:
                if SystemAction.PRODUCTS_LIST in allowed_actions:
                    serial_match = exists(
                        select(col(Product.id))
                        .where(col(Product.id_product_catalog) == col(ProductCatalog.id))
                        .where(col(Product.is_deleted) == False)
                        .where(like_ci(col(Product.serial_number), term))
                    )
                    cat_rows = session.exec(
                        select(
                            col(ProductCatalog.id),
                            col(ProductCatalog.title),
                            col(ProductCatalog.unit),
                            col(ProductCategory.title),
                        )
                        .join(
                            ProductCategory,
                            col(ProductCategory.id) == col(ProductCatalog.id_category),
                            isouter=True,
                        )
                        .where(col(ProductCatalog.is_deleted) == False)
                        .where(
                            or_(
                                like_ci(col(ProductCatalog.title), term),
                                like_ci(col(ProductCatalog.description), term),
                                serial_match,
                            )
                        )
                        .order_by(col(ProductCatalog.title).asc())
                        .limit(limit)
                    ).all()
                    hits: List[CatalogSearchHit] = [
                        CatalogSearchHit(
                            id=pid,
                            title=title,
                            subtitle=f"{cat_title or 'Без категорії'} • {unit or '—'}",
                            badge="Позиція",
                            url=f"{routes.CATALOG_PRODUCTS_VIEW_ID}{pid}",
                        )
                        for pid, title, unit, cat_title in cat_rows
                    ]

                    sn_rows = session.execute(
                        sa_select(
                            col(Product.id),
                            col(Product.serial_number),
                            col(ProductCatalog.id),
                            col(ProductCatalog.title),
                            col(Storage.title),
                        )
                        .join(
                            ProductCatalog,
                            col(ProductCatalog.id) == col(Product.id_product_catalog),
                        )
                        .join(Storage, col(Storage.id) == col(Product.id_storage))
                        .where(col(Product.is_deleted) == False)
                        .where(col(Product.serial_number).is_not(None))
                        .where(col(Product.serial_number) != "")
                        .where(like_ci(col(Product.serial_number), term))
                        .order_by(col(Product.id).desc())
                        .limit(limit)
                    ).all()
                    can_view_units = SystemAction.REPORTS_UNITS in allowed_actions
                    for uid, serial, cid, ctitle, st_title in sn_rows:
                        hits.append(
                            CatalogSearchHit(
                                id=uid,
                                title=f"SN: {serial}",
                                subtitle=f"{ctitle} • {st_title}",
                                badge="Одиниця",
                                url=(
                                    f"{routes.REPORTS_UNITS_VIEW_ID}{uid}"
                                    if can_view_units
                                    else f"{routes.CATALOG_PRODUCTS_VIEW_ID}{cid}"
                                ),
                            )
                        )

                    if hits:
                        groups.append(
                            CatalogSearchGroup(
                                key="products",
                                label="Каталог ТМЦ та серійні номери",
                                icon="package",
                                list_url=routes.CATALOG_PRODUCTS,
                                hits=hits,
                            )
                        )

                if SystemAction.STORAGE_LIST in allowed_actions:
                    st_rows = session.exec(
                        select(
                            col(Storage.id),
                            col(Storage.title),
                            col(Storage.type),
                            col(Storage.address),
                        )
                        .where(col(Storage.is_deleted) == False)
                        .where(col(Storage.type) != StorageType.CLIENT)
                        .where(
                            or_(
                                like_ci(col(Storage.title), term),
                                like_ci(col(Storage.address), term),
                            )
                        )
                        .order_by(col(Storage.title).asc())
                        .limit(limit)
                    ).all()
                    if st_rows:
                        groups.append(
                            CatalogSearchGroup(
                                key="storages",
                                label="Об'єкти підприємства",
                                icon="warehouse",
                                list_url=routes.CATALOG_STORAGES,
                                hits=[
                                    CatalogSearchHit(
                                        id=sid,
                                        title=title,
                                        subtitle=addr or "Адресу не вказано",
                                        badge=storage_type_list.get(stype, "Об'єкт"),
                                        url=f"{routes.CATALOG_STORAGES_VIEW_ID}{sid}",
                                    )
                                    for sid, title, stype, addr in st_rows
                                ],
                            )
                        )

                if SystemAction.CLIENT_LIST in allowed_actions:
                    contract_match = exists(
                        select(col(ClientIssue.id))
                        .join(Movement, col(Movement.id) == col(ClientIssue.id))
                        .where(col(Movement.id_destination_storage) == col(Storage.id))
                        .where(col(Movement.status) != MovementsStatus.CANCELED)
                        .where(like_ci(col(ClientIssue.contract_number), term))
                    )
                    cl_rows = session.exec(
                        select(col(Storage.id), col(Storage.title), col(Storage.address))
                        .where(col(Storage.is_deleted) == False)
                        .where(col(Storage.type) == StorageType.CLIENT)
                        .where(
                            or_(
                                like_ci(col(Storage.title), term),
                                like_ci(col(Storage.address), term),
                                contract_match,
                            )
                        )
                        .order_by(col(Storage.title).asc())
                        .limit(limit)
                    ).all()
                    if cl_rows:
                        groups.append(
                            CatalogSearchGroup(
                                key="clients",
                                label="Клієнти",
                                icon="users",
                                list_url=routes.CATALOG_CLIENTS,
                                hits=[
                                    CatalogSearchHit(
                                        id=cid,
                                        title=title,
                                        subtitle=addr or "Адресу не вказано",
                                        badge="Клієнт",
                                        url=f"{routes.CATALOG_CLIENTS_VIEW_ID}{cid}",
                                    )
                                    for cid, title, addr in cl_rows
                                ],
                            )
                        )

                if SystemAction.SUPPLIERS_LIST in allowed_actions:
                    sup_rows = session.exec(
                        select(
                            col(Supplier.id),
                            col(Supplier.title),
                            col(Supplier.edrpou),
                            col(Supplier.contact_person),
                        )
                        .where(col(Supplier.is_deleted) == False)
                        .where(
                            or_(
                                like_ci(col(Supplier.title), term),
                                like_ci(col(Supplier.edrpou), term),
                                like_ci(col(Supplier.contact_person), term),
                            )
                        )
                        .order_by(col(Supplier.title).asc())
                        .limit(limit)
                    ).all()
                    if sup_rows:
                        groups.append(
                            CatalogSearchGroup(
                                key="suppliers",
                                label="Постачальники",
                                icon="truck",
                                list_url=routes.CATALOG_SUPPLIERS,
                                hits=[
                                    CatalogSearchHit(
                                        id=sup_id,
                                        title=title,
                                        subtitle=" • ".join(p for p in (edrpou, contact) if p)
                                        or "Без реквізитів",
                                        badge="Постачальник",
                                        url=f"{routes.CATALOG_SUPPLIERS_VIEW_ID}{sup_id}",
                                    )
                                    for sup_id, title, edrpou, contact in sup_rows
                                ],
                            )
                        )

                if SystemAction.OWNERS_LIST in allowed_actions:
                    own_rows = session.exec(
                        select(col(Owner.id), col(Owner.title), col(Owner.description))
                        .where(col(Owner.is_deleted) == False)
                        .where(like_ci(col(Owner.title), term))
                        .order_by(col(Owner.title).asc())
                        .limit(limit)
                    ).all()
                    if own_rows:
                        groups.append(
                            CatalogSearchGroup(
                                key="owners",
                                label="Власники ТМЦ",
                                icon="user-round",
                                list_url=routes.CATALOG_OWNERS,
                                hits=[
                                    CatalogSearchHit(
                                        id=oid,
                                        title=title,
                                        subtitle=desc or "Власник балансу ТМЦ",
                                        badge="Власник",
                                        url=f"{routes.CATALOG_OWNERS_VIEW_ID}{oid}",
                                    )
                                    for oid, title, desc in own_rows
                                ],
                            )
                        )

            return groups
        except Exception as e:
            print(f"[CatalogHubService][global_search][ERROR] {e}")
            raise
