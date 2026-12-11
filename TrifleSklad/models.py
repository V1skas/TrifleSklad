import sqlite3
from datetime import datetime
from typing import ClassVar, List, Optional

from sqlalchemy import Column, DateTime, Index, String, Text, UniqueConstraint, event, func
from sqlalchemy.engine import Engine
from sqlmodel import Field, Relationship

import reflex as rx

from TrifleSklad.utils.clock import now_local


def _sqlite_lower(value: Optional[str]) -> Optional[str]:
    return value.lower() if isinstance(value, str) else value


def _sqlite_upper(value: Optional[str]) -> Optional[str]:
    return value.upper() if isinstance(value, str) else value


@event.listens_for(Engine, "connect")
def _register_sqlite_unicode_functions(dbapi_connection, _connection_record) -> None:
    # На проді використовується MySQL (де LOWER/UPPER нативно підтримують UTF-8
    # і немає методу create_function), а SQLite використовується лише на тестовій
    # машині (де вбудований LOWER() працює тільки для ASCII).
    if isinstance(dbapi_connection, sqlite3.Connection):
        dbapi_connection.create_function("lower", 1, _sqlite_lower)
        dbapi_connection.create_function("upper", 1, _sqlite_upper)

# `rx.Model` завжди оголошує успадковане `id: Optional[int] = Field(primary_key=True)`.
# У SQLModel 0.0.39 (на відміну від 0.0.24, з якою створювались наявні таблиці)
# це поле лишається РЕАЛЬНОЮ мапленою колонкою навіть якщо підклас визначає свій
# власний (складений) первинний ключ — фізичні таблиці цієї колонки не мають.
# `id: ClassVar[None] = None` виключає поле з pydantic/SQLAlchemy-мапінгу повністю
# (без міграції) для таблиць із самостійним PK, перелічених нижче.


class RolesActions(rx.Model, table=True):
    __tablename__ = "roles_actions" # type: ignore

    id: ClassVar[None] = None
    # Table columns
    role_id: int = Field(default=None, foreign_key="roles.id", primary_key=True)
    action_id: int = Field(default=None, foreign_key="actions.id", primary_key=True)


class UsersActions(rx.Model, table=True):
    __tablename__ = "users_actions" # type: ignore

    id: ClassVar[None] = None
    # Table columns
    id_user: str = Field(default=None, foreign_key="users.login", primary_key=True)
    id_action: int = Field(default=None, foreign_key="actions.id", primary_key=True)


class UsersRoles(rx.Model, table=True):
    __tablename__ = "users_roles" # type: ignore

    id: ClassVar[None] = None
    # Table columns
    id_user: str = Field(default=None, foreign_key="users.login", primary_key=True)
    id_role: int = Field(default=None, foreign_key="roles.id", primary_key=True)


class Role(rx.Model, table=True):
    __tablename__ = "roles" # type: ignore

    # Table columns
    id: int = Field(primary_key=True) # type: ignore
    title: str = Field(default=None, sa_column=Column("title", Text, nullable=False))
    description: Optional[str] = Field(default=None, sa_column=Column("description", Text, nullable=True))

    # Relationships
    actions: Optional[List['Action']] = Relationship(link_model=RolesActions)
    #users: Optional[List['User']] = Relationship(back_populates="roles", link_model=UsersRoles)


class Action(rx.Model, table=True):
    __tablename__ = "actions" # type: ignore

    # Table columns
    id: int = Field(primary_key=True) # type: ignore
    code: str = Field(default=None, nullable=False, unique=True)
    title: str = Field(default=None, sa_column=Column("title", Text, nullable=False))
    description: Optional[str] = Field(default=None, sa_column=Column("description", Text, nullable=True))

    # Relationships
    #roles: Optional[List['Role']] = Relationship(link_model=RolesActions)
    #users: Optional[List['User']] = Relationship(back_populates="actions", link_model=UsersActions)


class AuthToken(rx.Model, table=True):
    __tablename__ = "auth_tokens" # type: ignore

    # Table columns
    id: int = Field(primary_key=True, nullable=True) # type: ignore
    token: str = Field(nullable=False, unique=True)
    id_user: str = Field(foreign_key="users.login", nullable=False)
    # Ковзне вікно сесії: expires_at продовжується при кожному require_auth
    # (див. services/auth.py::AuthService.get_auth_token), last_activity_at —
    # для довідки/діагностики.
    expires_at: datetime = Field(
        default_factory=now_local,
        sa_column=Column("expires_at", DateTime, nullable=False, server_default=func.current_timestamp()),
    )
    last_activity_at: datetime = Field(
        default_factory=now_local,
        sa_column=Column("last_activity_at", DateTime, nullable=False, server_default=func.current_timestamp()),
    )

    # Relationships
    user: Optional['User'] = Relationship(back_populates="auth_tokens")


class AuditLog(rx.Model, table=True):
    __tablename__ = "audit_log" # type: ignore

    # Table columns
    id: int = Field(primary_key=True) # type: ignore
    id_user: str = Field(foreign_key="users.login", nullable=False)
    action: str = Field(nullable=False)  # "create" | "update" | "delete"
    table_name: str = Field(nullable=False, index=True)  # slug сутності = префікс права
    record_id: str = Field(nullable=False, index=True)  # str: уніфіковано (PK User — login)
    # JSON: BaseAuditAction.model_dump_json(). TEXT, а не VARCHAR — JSON може
    # бути великим (напр. правка ролі з десятками прав), а VARCHAR(255) від
    # AutoString на MySQL переповнюється (SQLite довжину не перевіряє).
    changes: str = Field(sa_column=Column("changes", Text, nullable=False))
    created_at: datetime = Field(
        default_factory=now_local,
        sa_column=Column("created_at", DateTime, nullable=False, server_default=func.current_timestamp()),
    )

    # Relationships
    user: Optional['User'] = Relationship()


class User(rx.Model, table=True):
    __tablename__ = "users" # type: ignore

    id: ClassVar[None] = None
    # Table columns
    login: str = Field(primary_key=True)
    id_worker: int = Field(default=None, foreign_key="workers.id")
    salt: str = Field(nullable=False)
    password_hash: str = Field(nullable=False)
    is_deleted: bool = Field(default=False, nullable=False)
    # Лічильник версії прав — звіряється з AppState.permissions_version_seen
    # для миттєвого застосування змін прав/ролі без релогіну.
    permissions_version: int = Field(default=0, nullable=False)

    # Relationships
    actions: Optional[List[Action]] = Relationship(link_model=UsersActions)
    roles: Optional[List[Role]] = Relationship(link_model=UsersRoles)
    worker: Optional['Worker'] = Relationship()
    auth_tokens: Optional[List[AuthToken]] = Relationship(back_populates="user")


class Worker(rx.Model, table=True):
    __tablename__ = "workers" # type: ignore

    # Table columns
    id: int = Field(primary_key=True) # type: ignore
    fio: str = Field(default="", sa_column=Column("fio", Text, nullable=False))
    phone_number: Optional[str] = Field(default=None, sa_column=Column("phone_number", Text, nullable=True))
    email: Optional[str] = Field(default=None, sa_column=Column("email", Text, nullable=True))
    position: Optional[str] = Field(default=None, sa_column=Column("position", Text, nullable=True))
    is_default: bool = Field(default=False, nullable=False)
    is_deleted: bool = Field(default=False, nullable=False)

    # Relationships
    #user: Optional[User] = Relationship(back_populates="worker")
    storages: Optional[List['Storage']] = Relationship(back_populates="responsible")
    issues: Optional[List['Issue']] = Relationship(back_populates="recipient")
    sales: Optional[List['Sale']] = Relationship(back_populates="responsible")
    client_issues: Optional[List['ClientIssue']] = Relationship(back_populates="recipient")


class ProductCategory(rx.Model, table=True):
    __tablename__ = "product_categories" # type: ignore

    # Table columns
    id: int = Field(primary_key=True) # type: ignore
    title: str = Field(default="", sa_column=Column("title", Text, nullable=False))
    description: Optional[str] = Field(default=None, sa_column=Column("description", Text, nullable=True))
    id_parent: Optional[int] = Field(default=None, foreign_key="product_categories.id", nullable=True)
    is_deleted: bool = Field(default=False, nullable=False)

    # Relationships
    products: Optional[List['ProductCatalog']] = Relationship(back_populates="category")


class ProductCatalog(rx.Model, table=True):
    __tablename__ = "products_catalog" # type: ignore
    __table_args__ = (
        Index("ix_products_catalog_cat_alive", "id_category", "is_deleted"),
    )

    # Table columns
    id: int = Field(primary_key=True) # type: ignore
    title: str = Field(default="", sa_column=Column("title", Text, nullable=False))
    description: Optional[str] = Field(default=None, sa_column=Column("description", Text, nullable=True))
    id_category: Optional[int] = Field(default=None, foreign_key="product_categories.id")
    unit: str = Field(default="", sa_column=Column("unit", Text, nullable=False))
    # Одиниця виміру ємності/подільної частини (лише для подільних ТМЦ, напр. «м», «л»).
    capacity_unit: Optional[str] = Field(default=None, sa_column=Column("capacity_unit", Text, nullable=True))
    divisible: bool = Field(default=False, nullable=False)
    uniq: bool = Field(default=False, nullable=False)
    capacity: float = Field(default=0, nullable=False)
    # Подільний ТМЦ без фіксованої ємності: capacity не задається в каталозі, а
    # вводиться вручну при кожному постачанні; ємність одиниці живе в Product.count.
    no_fixed_capacity: bool = Field(default=False, nullable=False)
    count: float = Field(default=0, nullable=False)
    is_deleted: bool = Field(default=False, nullable=False)

    # Relationships
    category: Optional[ProductCategory] = Relationship(back_populates="products")
    products: Optional[List['Product']] = Relationship(back_populates="product_catalog")


class Owner(rx.Model, table=True):
    __tablename__ = "owners" # type: ignore

    # Table columns
    id: int = Field(primary_key=True) # type: ignore
    title: str = Field(default="", sa_column=Column("title", Text, nullable=False))
    description: Optional[str] = Field(default=None, sa_column=Column("description", Text, nullable=True))
    is_default: bool = Field(default=False, nullable=False)
    is_deleted: bool = Field(default=False, nullable=False)

    # Relationships
    products: Optional[List['Product']] = Relationship(back_populates="owner")

class Supplier(rx.Model, table=True):
    __tablename__ = "suppliers" # type: ignore

    # Table columns
    id: int = Field(primary_key=True) # type: ignore
    title: str = Field(default="", sa_column=Column("title", Text, nullable=False))
    description: Optional[str] = Field(default=None, sa_column=Column("description", Text, nullable=True))
    address: str = Field(default="", sa_column=Column("address", Text, nullable=False))
    email: str = Field(default="", sa_column=Column("email", Text, nullable=False))
    contact_person: str = Field(default="", sa_column=Column("contact_person", Text, nullable=False))
    contact_phone: str = Field(default="", sa_column=Column("contact_phone", Text, nullable=False))
    edrpou: str = Field(default="", sa_column=Column("edrpou", Text, nullable=False))
    is_deleted: bool = Field(default=False, nullable=False)

    # Relationships
    admissions: Optional[List['Admission']] = Relationship(back_populates="supplier")

class Storage(rx.Model, table=True):
    __tablename__ = "storages" # type: ignore
    __table_args__ = (
        Index("ix_storages_type_alive", "type", "is_deleted"),
    )

    # Table columns
    id: int = Field(primary_key=True) # type: ignore
    type: int = Field(nullable=False)
    title: str = Field(sa_column=Column("title", Text, nullable=False))
    description: Optional[str] = Field(default=None, sa_column=Column("description", Text, nullable=True))
    address: str = Field(default="", sa_column=Column("address", Text, nullable=False))
    id_responsible: int = Field(default=0, nullable=False, foreign_key="workers.id")
    is_default: bool = Field(default=False, nullable=False)
    is_deleted: bool = Field(default=False, nullable=False)

    # Relationships
    responsible: Optional[Worker] = Relationship(back_populates="storages")
    products: Optional[List['Product']] = Relationship(back_populates="storage")


class Product(rx.Model, table=True):
    __tablename__ = "products"
    __table_args__ = (
        Index("ix_products_catalog_alive", "id_product_catalog", "is_deleted"),
        Index("ix_products_storage_alive", "id_storage", "is_deleted"),
        Index("ix_products_owner_alive", "id_owner", "is_deleted"),
        Index("ix_products_excluded_alive", "is_deleted", "excluded_from_accounting"),
        Index("ix_products_serial_prefix", "serial_number", mysql_length=64),
    )

    # Table columns
    id: int = Field(primary_key=True)
    serial_number: str = Field(default=None, sa_column=Column("serial_number", Text, nullable=True))
    id_product_catalog: int = Field(foreign_key="products_catalog.id", nullable=False)
    id_storage: int = Field(foreign_key="storages.id", nullable=False)
    id_owner: int = Field(foreign_key="owners.id", nullable=False)
    # Для подільного ТМЦ: посилання на одиницю-«батька», від якої відділили цю частину.
    id_parent: Optional[int] = Field(default=None, foreign_key="products.id", nullable=True)
    # Поточна ємність/залишок одиниці. Дробове число — для подільного ТМЦ без
    # фіксованої ємності ємність вводиться вручну і може бути дробовою (напр. 0.75).
    count: float = Field(default=1, nullable=False)
    is_deleted: bool = Field(default=False, nullable=False)
    # Виключено з бухгалтерського обліку (виставляється при оформленні повернення).
    excluded_from_accounting: bool = Field(default=False, nullable=False)
    # Ручна вартість саме цієї одиниці при постачанні (TS-53). NULL — вартість
    # рахується пропорційно заповненню від базової ціни позиції.
    price: Optional[float] = Field(default=None, nullable=True)

    # Relationship
    product_catalog: Optional[ProductCatalog] = Relationship(back_populates="products")
    storage: Optional[Storage] = Relationship(back_populates="products")
    owner: Optional[Owner] = Relationship(back_populates="products")


class MovementProducts(rx.Model, table=True):
    __tablename__ = "movements_products"

    id: ClassVar[None] = None
    # Table columns
    id_movement_product: int = Field(primary_key=True, foreign_key="movements_products_catalog.id")
    id_product: int = Field(primary_key=True, foreign_key="products.id")


class Movement(rx.Model, table=True):
    __tablename__ = "movements"
    __table_args__ = (
        Index("ix_movements_in_storage_id", "id_incoming_storage", "id"),
        Index("ix_movements_dst_storage_id", "id_destination_storage", "id"),
        Index("ix_movements_date_id", "date", "id"),
    )

    # Table columns
    id: int = Field(primary_key=True)
    type: int = Field(nullable=False)
    id_user: str = Field(foreign_key="users.login", nullable=False)
    id_incoming_storage: int = Field(foreign_key="storages.id", nullable=True)
    id_destination_storage: int = Field(foreign_key="storages.id", nullable=True)
    id_incoming_owner: int = Field(foreign_key="owners.id", nullable=True)
    id_destination_owner: int = Field(foreign_key="owners.id", nullable=True)
    date: str = Field(nullable=False)
    comment: str = Field(default=None, sa_column=Column("comment", Text, nullable=True))
    status: int = Field(nullable=False)
    total_cost: float = Field(nullable=True)

    # Relationship
    products_catalog: Optional[List['MovementProductsCatalog']] = Relationship() # Relationship(back_populates="movement")
    incoming_storage: Optional['Storage'] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "Movement.id_incoming_storage"}
    )
    destination_storage: Optional['Storage'] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "Movement.id_destination_storage"}
    )
    incoming_owner: Optional['Owner'] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "Movement.id_incoming_owner"}
    )
    destination_owner: Optional['Owner'] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "Movement.id_destination_owner"}
    )


class MovementProductsCatalog(rx.Model, table=True):
    __tablename__ = "movements_products_catalog"
    __table_args__ = (
        Index("ix_mpc_catalog_movement", "id_product_catalog", "id_movement"),
        Index("ix_mpc_movement", "id_movement"),
    )

    # Table columns
    id: int = Field(primary_key=True)
    id_movement: int = Field(foreign_key="movements.id", nullable=False)
    id_product_catalog: int = Field(foreign_key="products_catalog.id", nullable=False)
    count: int = Field(default=0, nullable=False)
    price: float = Field(default=0.0, nullable=False)

    # Relationship
    # movement: Optional[Movement] = Relationship(back_populates="products_catalog")
    products: Optional[List[Product]] = Relationship(link_model=MovementProducts)
    product: Optional[ProductCatalog] = Relationship()


class PaymentType(rx.Model, table=True):
    __tablename__ = "payment_types"

    # Table columns
    id: int = Field(primary_key=True)
    title: str = Field(nullable=False, unique=True)
    description: Optional[str] = Field(default=None, sa_column=Column("description", Text, nullable=True))
    is_default: bool = Field(default=False, nullable=False)
    is_deleted: bool = Field(default=False, nullable=False)

    # Relationships


class NDSRate(rx.Model, table=True):
    __tablename__ = "nds_rates"

    # Table columns
    id: int = Field(primary_key=True)
    title: str = Field(nullable=False, unique=True)
    rate: float = Field(default=0.0, nullable=False)
    description: Optional[str] = Field(default=None, sa_column=Column("description", Text, nullable=True))
    is_default: bool = Field(default=False, nullable=False)
    is_deleted: bool = Field(default=False, nullable=False)


class Admission(rx.Model, table=True):
    __tablename__ = "admissions"
    __table_args__ = (
        Index("ix_admissions_supplier", "id_supplier"),
        Index("ix_admissions_payment_type", "id_payment_type"),
        Index("ix_admissions_nds_rate", "id_nds_rate"),
    )

    # Table columns
    id: int = Field(primary_key=True, foreign_key="movements.id", default=None)
    id_payment_type: int = Field(nullable=False, foreign_key="payment_types.id")
    id_supplier: int = Field(foreign_key="suppliers.id", nullable=False)
    flag_nds: bool = Field(default=False, nullable=False)
    id_nds_rate: Optional[int] = Field(default=None, foreign_key="nds_rates.id", nullable=True)
    dollar_rate: float = Field(default=0.0, nullable=False)
    invoice_number: Optional[str] = Field(default=None, sa_column=Column("invoice_number", Text, nullable=True))

    # Relationship
    supplier: Optional[Supplier] = Relationship(back_populates="admissions")
    movement: Optional[Movement] = Relationship()
    payment_type: Optional[PaymentType] = Relationship()
    nds_rate: Optional[NDSRate] = Relationship()


class Posting(rx.Model, table=True):
    """Оприбуткування ТМЦ поза постачанням (TS-55): структура як у Admission,
    але `id_supplier` та `id_payment_type` необов'язкові."""

    __tablename__ = "postings"
    __table_args__ = (
        Index("ix_postings_supplier", "id_supplier"),
        Index("ix_postings_payment_type", "id_payment_type"),
        Index("ix_postings_nds_rate", "id_nds_rate"),
    )

    id: int = Field(primary_key=True, foreign_key="movements.id", default=None)
    id_payment_type: Optional[int] = Field(default=None, nullable=True, foreign_key="payment_types.id")
    id_supplier: Optional[int] = Field(default=None, nullable=True, foreign_key="suppliers.id")
    flag_nds: bool = Field(default=False, nullable=False)
    id_nds_rate: Optional[int] = Field(default=None, foreign_key="nds_rates.id", nullable=True)
    dollar_rate: float = Field(default=0.0, nullable=False)
    invoice_number: Optional[str] = Field(default=None, sa_column=Column("invoice_number", Text, nullable=True))

    # Relationship
    supplier: Optional[Supplier] = Relationship()
    movement: Optional[Movement] = Relationship()
    payment_type: Optional[PaymentType] = Relationship()
    nds_rate: Optional[NDSRate] = Relationship()


class Issue(rx.Model, table=True):
    __tablename__ = "issues"

    # Table columns
    id: int = Field(primary_key=True, foreign_key="movements.id")
    id_recipient: int = Field(foreign_key="workers.id", nullable=False)

    # Relationship
    recipient: Optional[Worker] = Relationship(back_populates="issues")
    movement: Optional[Movement] = Relationship()


class ClientIssue(rx.Model, table=True):
    __tablename__ = "client_issues"

    # Table columns
    id: int = Field(primary_key=True, foreign_key="movements.id")
    id_recipient: int = Field(foreign_key="workers.id", nullable=False)
    contract_number: str = Field(default="", sa_column=Column("contract_number", Text, nullable=False))
    installation_address: str = Field(default="", sa_column=Column("installation_address", Text, nullable=False))

    # Relationship
    recipient: Optional[Worker] = Relationship(back_populates="client_issues")
    movement: Optional[Movement] = Relationship()


class Sale(rx.Model, table=True):
    __tablename__ = "sales"

    # Table columns
    id: int = Field(primary_key=True, foreign_key="movements.id")
    id_responsible: int = Field(foreign_key="workers.id", nullable=False)
    client_info: Optional[str] = Field(default=None, sa_column=Column("client_info", Text, nullable=True))

    # Relationship
    responsible: Optional[Worker] = Relationship(back_populates="sales")
    movement: Optional[Movement] = Relationship()


class SaleReturn(rx.Model, table=True):
    __tablename__ = "sale_returns"

    # Table columns
    id: int = Field(primary_key=True, foreign_key="movements.id")
    # Вихідний продаж, за яким оформлено повернення.
    id_sale: int = Field(foreign_key="sales.id", nullable=False)

    # Relationship
    sale: Optional[Sale] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "SaleReturn.id_sale"}
    )
    movement: Optional[Movement] = Relationship()


class Request(rx.Model, table=True):
    __tablename__ = "requests"

    # Table columns
    id: int = Field(primary_key=True)
    type: int = Field(nullable=False)  # MovementsType.ISSUE / SALE
    id_author: str = Field(foreign_key="users.login", nullable=False)
    id_responsible: Optional[int] = Field(default=None, foreign_key="workers.id", nullable=True)
    id_destination_storage: Optional[int] = Field(default=None, foreign_key="storages.id", nullable=True)
    date: str = Field(nullable=False)
    comment: Optional[str] = Field(default=None, sa_column=Column("comment", Text, nullable=True))
    status: int = Field(default=0, nullable=False)  # RequestStatus
    id_movement: Optional[int] = Field(default=None, foreign_key="movements.id", nullable=True)
    is_deleted: bool = Field(default=False, nullable=False)

    # Relationship
    author: Optional['User'] = Relationship()
    responsible: Optional['Worker'] = Relationship()
    destination_storage: Optional['Storage'] = Relationship()
    movement: Optional['Movement'] = Relationship()
    products_catalog: Optional[List['RequestProductsCatalog']] = Relationship()


class RequestProducts(rx.Model, table=True):
    __tablename__ = "requests_products"

    id: ClassVar[None] = None
    # Table columns
    id_request_product: int = Field(primary_key=True, foreign_key="requests_products_catalog.id")
    id_product: int = Field(primary_key=True, foreign_key="products.id")


class RequestProductsCatalog(rx.Model, table=True):
    __tablename__ = "requests_products_catalog"

    # Table columns
    id: int = Field(primary_key=True)
    id_request: int = Field(foreign_key="requests.id", nullable=False)
    id_product_catalog: int = Field(foreign_key="products_catalog.id", nullable=False)
    # Для подільного ТМЦ: count — кількість цілих одиниць (повна ємність),
    # part_amount — обсяг частини від однієї додаткової одиниці (1..ємність-1) або NULL.
    # Для неподільного: count — кількість одиниць, part_amount завжди NULL.
    count: int = Field(default=0, nullable=False)
    part_amount: Optional[int] = Field(default=None, nullable=True)

    # Relationship
    product: Optional['ProductCatalog'] = Relationship()
    products: Optional[List[Product]] = Relationship(link_model=RequestProducts)


class SystemSetting(rx.Model, table=True):
    __tablename__ = "system_settings" # type: ignore

    id: ClassVar[None] = None
    # Table columns
    key: str = Field(primary_key=True, max_length=128)
    value: str = Field(default="", sa_column=Column("value", Text, nullable=False))
    updated_at: Optional[datetime] = Field(
        default_factory=now_local,
        sa_column=Column("updated_at", DateTime, nullable=True),
    )
    updated_by: Optional[str] = Field(default=None, foreign_key="users.login", nullable=True)


class LegacyMigrationMap(rx.Model, table=True):
    """Таблиця ідемпотентності перенесення даних зі старого складу (TS-55)."""

    __tablename__ = "legacy_migration_map"
    __table_args__ = (
        UniqueConstraint("entity_type", "legacy_key", name="uq_legacy_migration_map_entity_key"),
    )

    id: int = Field(primary_key=True)
    entity_type: str = Field(sa_column=Column("entity_type", String(64), nullable=False))
    legacy_key: str = Field(sa_column=Column("legacy_key", String(191), nullable=False))
    target_id: int = Field(nullable=False)
    created_at: str = Field(sa_column=Column("created_at", String(64), nullable=False))
    details: Optional[str] = Field(default=None, sa_column=Column("details", Text, nullable=True))
