from typing import List, Optional

from pydantic import BaseModel


class CategoryTreeNode(BaseModel):
    """Вузол дерева категорій для бокової панелі каталогу."""

    id: int
    id_str: str
    title: str
    description: str = ""
    id_parent: Optional[int] = None
    depth: int = 0
    indent_px: str = "0px"
    has_children: bool = False
    direct_products_count: int = 0
    subtree_products_count: int = 0
    full_path: str = ""


class CatalogSearchHit(BaseModel):
    """Окремий результат наскрізного пошуку в хабі /catalog."""

    id: int
    title: str
    subtitle: str = ""
    badge: str = ""
    url: str


class CatalogSearchGroup(BaseModel):
    """Група результатів пошуку за підрозділом каталогу."""

    key: str
    label: str
    icon: str
    list_url: str
    hits: List[CatalogSearchHit] = []


class AttentionProductRow(BaseModel):
    """Позиція ТМЦ з нульовим залишком для блоку «Потребують уваги»."""

    id: int
    title: str
    category_title: str = "—"
    unit: str = ""
    url: str


class CatalogSectionCard(BaseModel):
    """Картка підрозділу каталогу в індексі на /catalog."""

    key: str
    title: str
    description: str
    icon: str
    url: str
    count: int = 0


class ProductSummaryStats(BaseModel):
    """Ключові показники картки 360° позиції каталогу ТМЦ."""

    total_label: str = "0"
    warehouse_label: str = "0"
    sites_label: str = "0"
    clients_label: str = "0"
    excluded_label: str = "0 од."
    excluded_count: int = 0


class CatalogProductRow(BaseModel):
    """Плоский рядок таблиці позицій «Каталогу ТМЦ»."""

    id: int
    title: str
    description: str = ""
    category_id: Optional[int] = None
    category_title: str = "—"
    unit: str = ""
    divisible: bool = False
    uniq: bool = False
    no_fixed_capacity: bool = False
    capacity_label: str = "—"
    total_stock: float = 0.0
    total_stock_label: str = "0"
    units_count: int = 0
    units_count_label: str = "0"
    storages_count: int = 0
    excluded_count: int = 0
    has_excluded: bool = False


class CatalogUnitRow(BaseModel):
    """Плоский рядок для перемикача «Одиниці та SN» у «Каталозі ТМЦ»."""

    id: int
    catalog_id: int
    catalog_title: str
    unit: str = ""
    serial_number: str = "—"
    has_serial: bool = False
    uniq: bool = False
    divisible: bool = False
    no_fixed_capacity: bool = False
    remain_label: str = "—"
    storage_id: int = 0
    storage_title: str = "—"
    owner_id: int = 0
    owner_title: str = "—"
    excluded_from_accounting: bool = False


class StorageBreakdownRow(BaseModel):
    """Розподіл залишку позиції ТМЦ або власника за об'єктами."""

    storage_id: int
    storage_title: str
    storage_type: int = 0
    storage_type_label: str = "—"
    owner_id: int = 0
    owner_title: str = "—"
    total_count_label: str = "0"
    units_count: int = 0
    units_label: str = "0"
    excluded_count: int = 0
    storage_url: str = ""


class UnitDetailRow(BaseModel):
    """Рядок конкретної одиниці ТМЦ у Drawer та 360°-картці."""

    id: int
    catalog_id: int
    catalog_title: str
    unit: str = ""
    serial_number: str = ""
    remain_label: str = "—"
    storage_id: int = 0
    storage_title: str = "—"
    owner_id: int = 0
    owner_title: str = "—"
    excluded_from_accounting: bool = False
    product_url: str = ""
    unit_url: str = ""


class ClientDeviceRow(BaseModel):
    """Обладнання у клієнта (з підтягнутим договором та адресою монтажу з ClientIssue)."""

    id: int
    catalog_id: int
    catalog_title: str
    unit: str = ""
    serial_number: str = ""
    remain_label: str = "—"
    owner_title: str = "—"
    excluded_from_accounting: bool = False
    contract_number: str = "—"
    installation_address: str = "—"
    issue_date: str = ""
    movement_url: str = ""
    product_url: str = ""
    unit_url: str = ""


class CatalogMovementRow(BaseModel):
    """Рядок останніх рухів для Drawer і 360°-картки."""

    id: int
    type_label: str
    date: str
    route: str
    owner_route: str = ""
    status: int = 0
    status_label: str = "—"
    qty_label: str = ""
    total_cost_label: str = ""
    url: str = ""


class StorageRow(BaseModel):
    """Рядок таблиці «Об'єкти підприємства»."""

    id: int
    type: int
    type_label: str
    title: str
    address: str = ""
    description: str = ""
    responsible_id: int = 0
    responsible_fio: str = "—"
    is_default: bool = False
    catalog_positions_count: int = 0
    units_count: int = 0
    excluded_count: int = 0


class ClientRow(BaseModel):
    """Рядок таблиці «Клієнти»."""

    id: int
    title: str
    address: str = ""
    description: str = ""
    responsible_id: int = 0
    responsible_fio: str = "—"
    is_default: bool = False
    contract_number: str = "—"
    installation_address: str = ""
    catalog_positions_count: int = 0
    units_count: int = 0
    excluded_count: int = 0


class SupplierRow(BaseModel):
    """Рядок таблиці «Постачальники»."""

    id: int
    title: str
    edrpou: str = ""
    contact_person: str = ""
    contact_phone: str = ""
    email: str = ""
    address: str = ""
    description: str = ""
    admissions_count: int = 0
    total_sum: float = 0.0
    total_sum_label: str = "0.00"
    last_date: str = "—"


class SupplierAdmissionRow(BaseModel):
    """Рядок постачання конкретного постачальника."""

    id: int
    date: str
    invoice_number: str = "—"
    payment_type: str = "—"
    nds_label: str = "—"
    status: int = 0
    status_label: str = "—"
    total_cost_label: str = "0.00"
    items_summary: str = ""
    url: str = ""


class OwnerRow(BaseModel):
    """Рядок таблиці «Власники ТМЦ»."""

    id: int
    title: str
    description: str = ""
    is_default: bool = False
    catalog_positions_count: int = 0
    units_count: int = 0
    storages_count: int = 0
    excluded_count: int = 0


class PaymentTypeRow(BaseModel):
    """Рядок таблиці «Типи оплат»."""

    id: int
    title: str
    description: str = ""
    is_default: bool = False
    admissions_count: int = 0


class NdsRateRow(BaseModel):
    """Рядок таблиці «Ставки ПДВ»."""

    id: int
    title: str
    rate: float = 0.0
    rate_label: str = "0"
    description: str = ""
    is_default: bool = False
    admissions_count: int = 0


class BalancePositionRow(BaseModel):
    """Агрегований рядок позиції каталогу ТМЦ на балансі власника, об'єкта або клієнта."""

    catalog_id: int
    title: str
    category_title: str = "—"
    unit: str = ""
    uniq: bool = False
    divisible: bool = False
    no_fixed_capacity: bool = False
    capacity_label: str = "—"
    total_stock: float = 0.0
    total_stock_label: str = "0"
    units_count: int = 0
    units_count_label: str = "0"
    peers_count: int = 0
    excluded_count: int = 0
    has_excluded: bool = False
    product_url: str = ""
