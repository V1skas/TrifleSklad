"""Двигун перенесення даних зі старого складу PostgreSQL у TrifleSklad (TS-55).

Підтримує:
- три контури: Склад (усі >0), Техплощадки (серійні + несерійні >0), Клієнти (активні серійні + усі несерійні status=3 >0);
- перерахунок USD -> UAH за історичним курсом НБУ на дату постачання + збереження курсу;
- санітайзер штрихкоду в ціні (`tovars.id = 15585`: `10364407240.0`);
- прапорець `excluded_from_accounting = True` та окремий `Owner` для всіх перенесених одиниць;
- дедуплікацію з уже наповненою («брудною») БД та ідемпотентність через `legacy_migration_map`;
- безпечний донакат несерійних позицій Контурів Б і В поверх уже мігрованої прод-БД;
- хронологічне проведення `ADMISSION` -> `ISSUE` / `CLIENT_ISSUE` зі штатним `AuditLog`;
- повний `--dry-run` через відкат єдиної транзакції БД.
"""

from __future__ import annotations

import base64
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy import func
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from TrifleSklad.audit.actions.category import CategoryCreated
from TrifleSklad.audit.actions.movement import (
    AdmissionCreated,
    ClientIssueCreated,
    IssueCreated,
    ReturnCreated,
    TransferCreated,
    WriteOffCreated,
)
from TrifleSklad.audit.actions.owner import OwnerCreated
from TrifleSklad.audit.actions.payment_type import PaymentTypeCreated
from TrifleSklad.audit.actions.product_catalog import ProductCatalogCreated
from TrifleSklad.audit.actions.storage import StorageCreated
from TrifleSklad.audit.actions.supplier import SupplierCreated
from TrifleSklad.audit.actions.worker import WorkerCreated
from TrifleSklad.audit.base import FieldChange, LineChange, MISSING_LABEL
from TrifleSklad.declared import (
    MovementsStatus,
    MovementsType,
    StorageType,
    format_amount,
    movements_status_list,
    storage_type_list,
)
from TrifleSklad.models import (
    Admission,
    AuditLog,
    ClientIssue,
    Issue,
    LegacyMigrationMap,
    Movement,
    MovementProducts,
    MovementProductsCatalog,
    Owner,
    PaymentType,
    Product,
    ProductCatalog,
    ProductCategory,
    Storage,
    Supplier,
    User,
    Worker,
)
from TrifleSklad.services.auth import generate_password_hash
from TrifleSklad.utils.clock import now_local
from scripts.legacy_migrator.rates import NbuRatesProvider, normalize_iso_date
from scripts.legacy_migrator.source import LegacySnapshot

AUDIT_SUMMARY_AUTO_MIGRATION = "Створено автоматично під час перенесення бекапу старого складу"

MOVEMENT_FLUSH_BATCH_SIZE = 1000

MOVEMENT_AUDIT_TABLES: Tuple[str, ...] = (
    "write_offs",
    "movements",
    "returns",
    "admissions",
    "postings",
    "issues",
    "client_issues",
    "sales",
    "sale_returns",
)

LEGACY_UNIT_MAP: Dict[int, str] = {
    1: "шт",
    2: "м",
    3: "пач",
    4: "бух",
    5: "л",
    6: "см",
}


def _norm_ws(value: Optional[str]) -> str:
    return " ".join((value or "").split())


def _norm_key(value: Optional[str]) -> str:
    return _norm_ws(value).lower()


def _is_meaningful_serial(serial: str) -> bool:
    s = serial.strip()
    return bool(s) and s.lower() != "б/н"


def _strip_matching_quotes(val: str) -> str:
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
        return val[1:-1]
    return val


def _clean_legacy_remark(raw: Optional[str]) -> str:
    """Очищує примітку зі старої БД, декодуючи застарілий Rails-YAML (`--- \\n- !binary | ...`)."""
    if not raw:
        return ""
    stripped = raw.strip()
    if not (stripped == "---" or stripped.startswith("---\n") or stripped.startswith("--- ")):
        return _norm_ws(raw)

    chunks: List[str] = []
    if "\n" not in stripped:
        tail = stripped[3:].strip()
        if tail.startswith("- !binary"):
            b64_part = tail.split("|", 1)[1].strip() if "|" in tail else ""
            if b64_part:
                try:
                    decoded = base64.b64decode(b64_part).decode("utf-8", errors="replace")
                    cleaned = _norm_ws(decoded)
                    if cleaned:
                        chunks.append(cleaned)
                except Exception:
                    cleaned = _norm_ws(b64_part)
                    if cleaned:
                        chunks.append(cleaned)
        elif tail.startswith("- "):
            cleaned = _norm_ws(_strip_matching_quotes(tail[2:].strip()))
            if cleaned:
                chunks.append(cleaned)
        return "; ".join(chunks)

    lines = stripped.splitlines()
    i = 1
    n = len(lines)
    while i < n:
        line = lines[i]
        sline = line.strip()
        if not sline:
            i += 1
            continue
        if sline.startswith("- !binary"):
            b64_parts: List[str] = []
            if "|" in sline:
                inline = sline.split("|", 1)[1].strip()
                if inline:
                    b64_parts.append(inline)
            i += 1
            while i < n:
                nxt = lines[i]
                if not nxt.strip():
                    i += 1
                    continue
                if nxt.startswith((" ", "\t")) and not nxt.lstrip().startswith("- "):
                    b64_parts.append(nxt.strip())
                    i += 1
                    continue
                break
            if b64_parts:
                b64_joined = "".join(b64_parts)
                try:
                    decoded = base64.b64decode(b64_joined).decode("utf-8", errors="replace")
                    cleaned = _norm_ws(decoded)
                except Exception:
                    cleaned = _norm_ws(b64_joined)
                if cleaned:
                    chunks.append(cleaned)
            continue
        if sline.startswith("- "):
            val = _strip_matching_quotes(sline[2:].strip())
            cleaned = _norm_ws(val)
            if cleaned:
                chunks.append(cleaned)
        i += 1

    return "; ".join(chunks)


def _ensure_period(text: str) -> str:
    s = text.strip()
    if not s:
        return ""
    if s[-1] in (".", "!", "?"):
        return s
    return f"{s}."


def _build_issue_comment(
    base_text: str,
    *,
    row_remark: str = "",
    tovar_remark: str = "",
    project_number: str = "",
) -> str:
    parts: List[str] = [_ensure_period(base_text)]
    if project_number:
        parts.append(_ensure_period(f"Проєкт: {project_number}"))
    if row_remark:
        parts.append(_ensure_period(f"Примітка: {row_remark}"))
    if tovar_remark and _norm_key(tovar_remark) != _norm_key(row_remark):
        parts.append(_ensure_period(f"Примітка партії: {tovar_remark}"))
    return " ".join(p for p in parts if p)


@dataclass
class MigrationReport:
    dry_run: bool = False
    warehouse_target_id: int = 0
    owner_id: int = 0
    payment_type_id: int = 0
    categories_created: int = 0
    categories_reused: int = 0
    catalog_created: int = 0
    catalog_reused: int = 0
    suppliers_created: int = 0
    suppliers_reused: int = 0
    workers_created: int = 0
    workers_reused: int = 0
    storages_created: int = 0
    storages_reused: int = 0
    contour_a_candidates: int = 0
    contour_a_migrated: int = 0
    contour_a_serial_migrated: int = 0
    contour_a_bulk_migrated: int = 0
    contour_b_candidates: int = 0
    contour_b_migrated: int = 0
    contour_b_serial_candidates: int = 0
    contour_b_serial_migrated: int = 0
    contour_b_bulk_candidates: int = 0
    contour_b_bulk_migrated: int = 0
    contour_c_total_serial_rows: int = 0
    contour_c_candidates: int = 0
    contour_c_migrated: int = 0
    contour_c_serial_candidates: int = 0
    contour_c_serial_migrated: int = 0
    contour_c_bulk_candidates: int = 0
    contour_c_bulk_migrated: int = 0
    products_created: int = 0
    skipped_already_mapped: int = 0
    skipped_existing_serials: List[Dict[str, Any]] = field(default_factory=list)
    sanitized_tovars: List[Dict[str, Any]] = field(default_factory=list)
    orphan_tech_field_rows: int = 0
    empty_client_name_rows: int = 0
    admissions_created: int = 0
    issues_created: int = 0
    client_issues_created: int = 0
    delta_relocated: int = 0
    delta_bulk_adjusted: int = 0
    delta_written_off: int = 0
    skipped_prod_modified_units: int = 0
    audit_logs_created: int = 0
    usd_tovars_converted: int = 0
    usd_rate_fallbacks: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class _UnitSpec:
    contour: str  # "A" | "B" | "C"
    map_entity_type: str  # "unit_wh" | "unit_tf" | "unit_out" | "unit_tf_bulk" | "unit_out_bulk"
    legacy_row_id: int
    tovar_id: int
    tovar_date: str
    supplier_id: int
    currency: int
    unit_price_orig: float
    unit_price_uah: float
    dollar_rate: float
    rate_date: str
    catalog_id: int
    catalog_title: str
    catalog_unit: str
    catalog_divisible: bool
    catalog_uniq: bool
    catalog_no_fixed_capacity: bool
    catalog_capacity: float
    serial_number: str
    qty: float
    warehouse_storage_id: int
    target_storage_id: int
    issue_date: Optional[str] = None
    recipient_worker_id: Optional[int] = None
    contract_number: str = ""
    installation_address: str = ""
    remark: str = ""
    tovar_remark: str = ""
    project_number: str = ""
    sanitized_note: str = ""
    is_bulk_issue: bool = False


@dataclass
class _DeltaItem:
    product: Product
    catalog_id: int
    catalog_title: str
    qty_display: float = 1.0
    mark_deleted: bool = False
    update_storage: bool = False


@dataclass
class _MovementJob:
    date: str
    priority: int  # 0=ADMISSION, 1=RETURN/MOVEMENT, 2=ISSUE, 3=CLIENT_ISSUE, 4=WRITE_OFF
    sort_key: str
    mtype: int
    map_entity_type: str
    map_key: str
    storage_src_id: Optional[int] = None
    storage_dst_id: Optional[int] = None
    supplier_id: Optional[int] = None
    payment_type_id: Optional[int] = None
    dollar_rate: float = 0.0
    recipient_id: Optional[int] = None
    contract_number: str = ""
    installation_address: str = ""
    comment: str = ""
    total_cost: float = 0.0
    unit_specs: List[_UnitSpec] = field(default_factory=list)
    delta_items: List[_DeltaItem] = field(default_factory=list)
    product_objs: Dict[Tuple[str, int], Product] = field(default_factory=dict)


def _format_unit_label(serial: str, count: float) -> str:
    chunks: List[str] = []
    if serial:
        chunks.append(f"s/n {serial}")
    chunks.append(f"залишок {format_amount(count)}")
    return " · ".join(chunks) if chunks else MISSING_LABEL


class _LegacyMigrator:
    def __init__(
        self,
        session: Session,
        snapshot: LegacySnapshot,
        rates: NbuRatesProvider,
        *,
        owner_title: str,
        payment_type_title: str,
        actor_login: str,
        target_warehouse_id: Optional[int],
        dry_run: bool,
    ) -> None:
        self.session = session
        self.snap = snapshot
        self.rates = rates
        self.owner_title = _norm_ws(owner_title) or "Старий склад"
        self.payment_type_title = _norm_ws(payment_type_title) or "Міграція (старий склад)"
        self.actor_login = actor_login
        self.target_warehouse_id = target_warehouse_id
        self.report = MigrationReport(dry_run=dry_run)

        self.now_iso = now_local().strftime("%Y-%m-%d %H:%M:%S")
        self.existing_maps: Dict[Tuple[str, str], int] = {}
        self.pending_maps: List[LegacyMigrationMap] = []
        self.pending_audits: List[AuditLog] = []

        # Лейбли в пам'яті для швидкого формування AuditLog без N+1 запитів до БД
        self.category_titles: Dict[int, str] = {}
        self.catalog_titles: Dict[int, str] = {}
        self.supplier_titles: Dict[int, str] = {}
        self.worker_fios: Dict[int, str] = {}
        self.storage_titles: Dict[int, str] = {}
        self.owner_titles: Dict[int, str] = {}
        self.payment_type_titles: Dict[int, str] = {}

    def _queue_audit(self, action_obj, record_id: int) -> None:
        self.pending_audits.append(
            AuditLog(
                id_user=self.actor_login,
                action=action_obj.action,
                table_name=action_obj.table_name,
                record_id=str(record_id),
                changes=action_obj.model_dump_json(exclude_none=True),
            )
        )

    def _record_map(
        self, entity_type: str, legacy_key: str, target_id: int, details: Optional[str] = None
    ) -> None:
        key = (entity_type, str(legacy_key))
        if key in self.existing_maps:
            return
        self.existing_maps[key] = target_id
        self.pending_maps.append(
            LegacyMigrationMap(
                entity_type=entity_type,
                legacy_key=str(legacy_key),
                target_id=target_id,
                created_at=self.now_iso,
                details=details,
            )
        )

    def _ensure_actor_and_fallbacks(self) -> Tuple[int, int, int, int]:
        """Гарантує наявність актора, резервного працівника, власника та типу оплати."""
        # Fallback worker
        workers = self.session.exec(select(Worker).where(Worker.is_deleted == False)).all()
        workers_by_norm = {_norm_key(w.fio): w for w in workers}
        for w in workers:
            self.worker_fios[w.id] = w.fio

        fallback_fio = "Відповідальний (старий склад)"
        fallback_worker = workers_by_norm.get(_norm_key(fallback_fio))
        if fallback_worker is None:
            fallback_worker = Worker(fio=fallback_fio, position="Архів міграції", is_default=False)
            self.session.add(fallback_worker)
            self.session.flush()
            self.worker_fios[fallback_worker.id] = fallback_worker.fio
            self.report.workers_created += 1
            act = WorkerCreated(summary=AUDIT_SUMMARY_AUTO_MIGRATION)
            act.fields["fio"] = FieldChange(new=fallback_worker.fio)
            act.fields["position"] = FieldChange(new=fallback_worker.position)
            self._queue_audit(act, fallback_worker.id)
        else:
            self.report.workers_reused += 1

        # Actor User
        actor = self.session.get(User, self.actor_login)
        if actor is None:
            salt = "legacy_migrator_salt_0000000000"[:32]
            actor = User(
                login=self.actor_login,
                id_worker=fallback_worker.id,
                salt=salt,
                password_hash=generate_password_hash("migrator_disabled", salt),
            )
            self.session.add(actor)
            self.session.flush()

        # Owner
        owners = self.session.exec(select(Owner).where(Owner.is_deleted == False)).all()
        owners_by_norm = {_norm_key(o.title): o for o in owners}
        owner = owners_by_norm.get(_norm_key(self.owner_title))
        if owner is None:
            owner = Owner(
                title=self.owner_title,
                description="Власник залишків, перенесених зі старого складу",
                is_default=False,
            )
            self.session.add(owner)
            self.session.flush()
            act = OwnerCreated(summary=AUDIT_SUMMARY_AUTO_MIGRATION)
            act.fields["title"] = FieldChange(new=owner.title)
            self._queue_audit(act, owner.id)
        self.owner_titles[owner.id] = owner.title
        self.report.owner_id = owner.id

        # PaymentType
        pts = self.session.exec(select(PaymentType).where(PaymentType.is_deleted == False)).all()
        pts_by_norm = {_norm_key(p.title): p for p in pts}
        pt = pts_by_norm.get(_norm_key(self.payment_type_title))
        if pt is None:
            pt = PaymentType(
                title=self.payment_type_title,
                description="Службовий тип оплати для перенесених постачань",
                is_default=False,
            )
            self.session.add(pt)
            self.session.flush()
            act = PaymentTypeCreated(summary=AUDIT_SUMMARY_AUTO_MIGRATION)
            act.fields["title"] = FieldChange(new=pt.title)
            self._queue_audit(act, pt.id)
        self.payment_type_titles[pt.id] = pt.title
        self.report.payment_type_id = pt.id

        return fallback_worker.id, owner.id, pt.id, workers_by_norm

    def _preload_existing_maps(self) -> None:
        rows = self.session.exec(select(LegacyMigrationMap)).all()
        for r in rows:
            self.existing_maps[(r.entity_type, r.legacy_key)] = int(r.target_id)

    def _sync_workers(self, fallback_worker_id: int) -> Tuple[Dict[int, int], Dict[int, int], Dict[str, int]]:
        workers = self.session.exec(select(Worker).where(Worker.is_deleted == False)).all()
        by_norm: Dict[str, Worker] = {_norm_key(w.fio): w for w in workers}
        for w in workers:
            self.worker_fios[w.id] = w.fio

        def _get_or_create_worker(
            fio: str, *, phone: Optional[str] = None, email: Optional[str] = None, position: Optional[str] = None
        ) -> Worker:
            norm = _norm_key(fio)
            if not norm:
                return self.session.get(Worker, fallback_worker_id)
            existing = by_norm.get(norm)
            if existing is not None:
                self.report.workers_reused += 1
                return existing
            w = Worker(
                fio=_norm_ws(fio),
                phone_number=(phone or "").strip() or None,
                email=(email or "").strip() or None,
                position=position,
                is_default=False,
            )
            self.session.add(w)
            self.session.flush()
            by_norm[norm] = w
            self.worker_fios[w.id] = w.fio
            self.report.workers_created += 1
            act = WorkerCreated(summary=AUDIT_SUMMARY_AUTO_MIGRATION)
            act.fields["fio"] = FieldChange(new=w.fio)
            if w.position:
                act.fields["position"] = FieldChange(new=w.position)
            self._queue_audit(act, w.id)
            return w

        rp_map: Dict[int, int] = {}
        for rp in self.snap.responsible_people:
            rpid = int(rp["id"])
            cached = self.existing_maps.get(("worker_rp", str(rpid)))
            if cached and cached in self.worker_fios:
                rp_map[rpid] = cached
                self.report.workers_reused += 1
                continue
            fio = _norm_ws(f"{rp.get('last_name') or ''} {rp.get('first_name') or ''}")
            w = _get_or_create_worker(
                fio, phone=rp.get("phones"), email=rp.get("email"), position="Відповідальний (старий склад)"
            )
            rp_map[rpid] = w.id
            self._record_map("worker_rp", str(rpid), w.id)

        user_map: Dict[int, int] = {}
        for u in self.snap.users:
            uid = int(u["id"])
            cached = self.existing_maps.get(("worker_user", str(uid)))
            if cached and cached in self.worker_fios:
                user_map[uid] = cached
                self.report.workers_reused += 1
                continue
            fio = _norm_ws(f"{u.get('f_name') or ''} {u.get('name') or ''}") or _norm_ws(u.get("login"))
            w = _get_or_create_worker(
                fio, email=u.get("email"), position="Користувач (старий склад)"
            )
            user_map[uid] = w.id
            self._record_map("worker_user", str(uid), w.id)

        return rp_map, user_map, {k: w.id for k, w in by_norm.items()}

    def _sync_suppliers(self) -> Tuple[Dict[int, int], int]:
        existing = self.session.exec(select(Supplier).where(Supplier.is_deleted == False)).all()
        by_norm: Dict[str, Supplier] = {_norm_key(s.title): s for s in existing}
        for s in existing:
            self.supplier_titles[s.id] = s.title

        def _ensure_sup(
            title: str,
            *,
            address: str = "",
            phones: str = "",
            email: str = "",
            contact_person: str = "",
            remark: Optional[str] = None,
        ) -> Supplier:
            norm = _norm_key(title)
            found = by_norm.get(norm)
            if found is not None:
                self.report.suppliers_reused += 1
                return found
            sup = Supplier(
                title=_norm_ws(title),
                address=_norm_ws(address),
                contact_phone=_norm_ws(phones),
                email=_norm_ws(email),
                contact_person=_norm_ws(contact_person),
                description=(remark or "").strip() or None,
                edrpou="",
            )
            self.session.add(sup)
            self.session.flush()
            by_norm[norm] = sup
            self.supplier_titles[sup.id] = sup.title
            self.report.suppliers_created += 1
            act = SupplierCreated(summary=AUDIT_SUMMARY_AUTO_MIGRATION)
            act.fields["title"] = FieldChange(new=sup.title)
            self._queue_audit(act, sup.id)
            return sup

        sup_map: Dict[int, int] = {}
        for s in self.snap.suppliers:
            sid = int(s["id"])
            cached = self.existing_maps.get(("supplier", str(sid)))
            if cached and cached in self.supplier_titles:
                sup_map[sid] = cached
                self.report.suppliers_reused += 1
                continue
            title = _norm_ws(s.get("name")) or f"Постачальник #{sid}"
            sup = _ensure_sup(
                title,
                address=s.get("address") or "",
                phones=s.get("phones") or "",
                email=s.get("email") or "",
                contact_person=s.get("contact_person") or "",
                remark=s.get("remark"),
            )
            sup_map[sid] = sup.id
            self._record_map("supplier", str(sid), sup.id)

        fallback_sup = _ensure_sup("Невідомий постачальник (архів)")
        return sup_map, fallback_sup.id

    def _sync_categories(self) -> Tuple[Dict[int, int], int]:
        existing = self.session.exec(
            select(ProductCategory).where(ProductCategory.is_deleted == False)
        ).all()
        by_key: Dict[Tuple[Optional[int], str], ProductCategory] = {
            (c.id_parent, _norm_key(c.title)): c for c in existing
        }
        for c in existing:
            self.category_titles[c.id] = c.title

        def _ensure_cat(title: str, id_parent: Optional[int]) -> ProductCategory:
            norm = _norm_key(title) or "без назви"
            k = (id_parent, norm)
            found = by_key.get(k)
            if found is not None:
                self.report.categories_reused += 1
                return found
            cat = ProductCategory(title=_norm_ws(title) or "Без назви", id_parent=id_parent)
            self.session.add(cat)
            self.session.flush()
            by_key[k] = cat
            self.category_titles[cat.id] = cat.title
            self.report.categories_created += 1
            act = CategoryCreated(summary=AUDIT_SUMMARY_AUTO_MIGRATION)
            act.fields["title"] = FieldChange(new=cat.title)
            if id_parent is not None:
                act.fields["id_parent"] = FieldChange(new=self.category_titles.get(id_parent, str(id_parent)))
            self._queue_audit(act, cat.id)
            return cat

        groups_by_id = {int(g["id"]): g for g in self.snap.tovar_groups}
        children: Dict[Optional[int], List[Dict[str, Any]]] = {}
        for g in self.snap.tovar_groups:
            pid = g.get("parent_id")
            pid = int(pid) if pid is not None and int(pid) in groups_by_id else None
            children.setdefault(pid, []).append(g)

        cat_map: Dict[int, int] = {}
        queue: List[Tuple[Optional[int], Optional[int]]] = [(None, None)]  # (legacy_pid, new_pid)
        visited: Set[int] = set()
        while queue:
            leg_pid, new_pid = queue.pop(0)
            for g in children.get(leg_pid, []):
                gid = int(g["id"])
                if gid in visited:
                    continue
                visited.add(gid)
                cached = self.existing_maps.get(("category", str(gid)))
                if cached and cached in self.category_titles:
                    cat_id = cached
                    self.report.categories_reused += 1
                else:
                    cat = _ensure_cat(g.get("name") or f"Категорія #{gid}", new_pid)
                    cat_id = cat.id
                    self._record_map("category", str(gid), cat_id)
                cat_map[gid] = cat_id
                queue.append((gid, cat_id))

        # Залишкові цикли (якщо раптом є)
        for gid, g in groups_by_id.items():
            if gid not in visited:
                cat = _ensure_cat(g.get("name") or f"Категорія #{gid}", None)
                cat_map[gid] = cat.id
                self._record_map("category", str(gid), cat.id)

        fallback_cat = _ensure_cat("Без категорії (старий склад)", None)
        return cat_map, fallback_cat.id

    def _sync_catalog(
        self, cat_map: Dict[int, int], fallback_cat_id: int
    ) -> Dict[int, ProductCatalog]:
        existing = self.session.exec(
            select(ProductCatalog).where(ProductCatalog.is_deleted == False)
        ).all()
        by_key: Dict[Tuple[str, str], ProductCatalog] = {
            (_norm_key(p.title), _norm_key(p.unit)): p for p in existing
        }
        by_id: Dict[int, ProductCatalog] = {p.id: p for p in existing}
        for p in existing:
            self.catalog_titles[p.id] = p.title

        tpl_map: Dict[int, ProductCatalog] = {}
        # Якщо дублікати мають різні input_type (напр. d-link des-3200-26: 203:0 і 204:1),
        # спершу обробляємо серійні (input_type=1), щоб карточка створилась як uniq=True.
        sorted_templates = sorted(
            self.snap.tovar_templates,
            key=lambda x: (-int(x.get("input_type") or 0), int(x["id"])),
        )
        for tt in sorted_templates:
            tid = int(tt["id"])
            cached = self.existing_maps.get(("catalog", str(tid)))
            if cached and cached in by_id:
                tpl_map[tid] = by_id[cached]
                self.report.catalog_reused += 1
                continue

            title = _norm_ws(tt.get("name")) or f"Товар #{tid}"
            unit_code = int(tt.get("unit") or 1)
            unit = LEGACY_UNIT_MAP.get(unit_code, "шт")
            input_type = int(tt.get("input_type") or 0)
            is_serial = input_type == 1

            key = (_norm_key(title), _norm_key(unit))
            found = by_key.get(key)
            if found is not None:
                tpl_map[tid] = found
                self.report.catalog_reused += 1
                self._record_map("catalog", str(tid), found.id)
                continue

            raw_gid = tt.get("tovar_group_id")
            target_cid = cat_map.get(int(raw_gid)) if raw_gid is not None else None
            if target_cid is None:
                target_cid = fallback_cat_id

            item = ProductCatalog(
                title=title,
                unit=unit,
                id_category=target_cid,
                uniq=is_serial,
                divisible=not is_serial,
                capacity=1.0 if is_serial else 0.0,
                no_fixed_capacity=not is_serial,
                count=0.0,
            )
            self.session.add(item)
            self.session.flush()
            by_key[key] = item
            by_id[item.id] = item
            self.catalog_titles[item.id] = item.title
            self.report.catalog_created += 1
            self._record_map("catalog", str(tid), item.id)

            act = ProductCatalogCreated(summary=AUDIT_SUMMARY_AUTO_MIGRATION)
            act.fields["title"] = FieldChange(new=item.title)
            act.fields["unit"] = FieldChange(new=item.unit)
            act.fields["id_category"] = FieldChange(new=self.category_titles.get(target_cid, str(target_cid)))
            self._queue_audit(act, item.id)

            tpl_map[tid] = item

        return tpl_map

    def _sync_warehouses_and_tech_fields(
        self, fallback_worker_id: int, user_map: Dict[int, int]
    ) -> Tuple[Dict[int, int], int, Dict[int, int], int]:
        existing = self.session.exec(select(Storage).where(Storage.is_deleted == False)).all()
        by_key: Dict[Tuple[int, str], Storage] = {
            (s.type, _norm_key(s.title)): s for s in existing
        }
        by_id: Dict[int, Storage] = {s.id: s for s in existing}
        for s in existing:
            self.storage_titles[s.id] = s.title

        def _ensure_storage(
            stype: int, title: str, *, address: str = "", resp_id: Optional[int] = None
        ) -> Storage:
            norm = _norm_key(title)
            found = by_key.get((stype, norm))
            if found is not None:
                self.report.storages_reused += 1
                return found
            st = Storage(
                type=stype,
                title=_norm_ws(title),
                address=_norm_ws(address),
                id_responsible=resp_id or fallback_worker_id,
                is_default=False,
            )
            self.session.add(st)
            self.session.flush()
            by_key[(stype, norm)] = st
            by_id[st.id] = st
            self.storage_titles[st.id] = st.title
            self.report.storages_created += 1

            act = StorageCreated(summary=AUDIT_SUMMARY_AUTO_MIGRATION)
            act.fields["type"] = FieldChange(new=storage_type_list.get(stype, str(stype)))
            act.fields["title"] = FieldChange(new=st.title)
            self._queue_audit(act, st.id)
            return st

        # Warehouses
        wh_map: Dict[int, int] = {}
        explicit_wh: Optional[Storage] = None
        if self.target_warehouse_id is not None:
            explicit_wh = by_id.get(self.target_warehouse_id)
            if explicit_wh is None:
                raise ValueError(
                    f"Вказаний --target-warehouse-id={self.target_warehouse_id} не знайдено серед живих складів!"
                )

        default_legacy_wh_id: Optional[int] = None
        for w in self.snap.warehouses:
            wid = int(w["id"])
            if default_legacy_wh_id is None or w.get("main") or wid == 6:
                default_legacy_wh_id = wid
            if explicit_wh is not None:
                wh_map[wid] = explicit_wh.id
                continue
            cached = self.existing_maps.get(("warehouse", str(wid)))
            if cached and cached in by_id:
                wh_map[wid] = cached
                self.report.storages_reused += 1
                continue
            resp = user_map.get(int(w["user_id"])) if w.get("user_id") is not None else None
            st = _ensure_storage(
                StorageType.WAREHOUSE, w.get("name") or f"Склад #{wid}", resp_id=resp
            )
            wh_map[wid] = st.id
            self._record_map("warehouse", str(wid), st.id)

        if explicit_wh is not None:
            default_wh_target_id = explicit_wh.id
        elif default_legacy_wh_id is not None:
            default_wh_target_id = wh_map[default_legacy_wh_id]
        else:
            default_wh_target_id = _ensure_storage(StorageType.WAREHOUSE, "склад Острина").id
        self.report.warehouse_target_id = default_wh_target_id

        # Tech fields
        tf_map: Dict[int, int] = {}
        for tf in self.snap.tech_fields:
            tfid = int(tf["id"])
            cached = self.existing_maps.get(("tech_field", str(tfid)))
            if cached and cached in by_id:
                tf_map[tfid] = cached
                self.report.storages_reused += 1
                continue
            resp = user_map.get(int(tf["user_id"])) if tf.get("user_id") is not None else None
            st = _ensure_storage(
                StorageType.TECHNICAL_SITE,
                tf.get("name") or f"Техплощадка #{tfid}",
                address=tf.get("address") or "",
                resp_id=resp,
            )
            tf_map[tfid] = st.id
            self._record_map("tech_field", str(tfid), st.id)

        fallback_tf = _ensure_storage(StorageType.TECHNICAL_SITE, "Невідома техплощадка (архів)")
        return wh_map, default_wh_target_id, tf_map, fallback_tf.id

    def _get_or_create_client(
        self,
        client_name: Optional[str],
        address: Optional[str],
        fallback_worker_id: int,
        client_cache: Dict[str, Storage],
    ) -> int:
        raw_name = _norm_ws(client_name)
        if not raw_name:
            self.report.empty_client_name_rows += 1
            raw_name = "Невідомий клієнт (архів)"
        norm = _norm_key(raw_name)
        if norm in client_cache:
            return client_cache[norm].id

        cached_id = self.existing_maps.get(("client", norm))
        if cached_id and cached_id in self.storage_titles:
            st = self.session.get(Storage, cached_id)
            if st is not None and not st.is_deleted:
                client_cache[norm] = st
                self.report.storages_reused += 1
                return st.id

        # Пошук серед наявних у БД клієнтів відбувається через попередньо завантажений `client_cache`
        st = Storage(
            type=StorageType.CLIENT,
            title=raw_name,
            address=_norm_ws(address),
            id_responsible=fallback_worker_id,
            is_default=False,
        )
        self.session.add(st)
        self.session.flush()
        client_cache[norm] = st
        self.storage_titles[st.id] = st.title
        self.report.storages_created += 1
        self._record_map("client", norm[:191], st.id)

        act = StorageCreated(summary=AUDIT_SUMMARY_AUTO_MIGRATION)
        act.fields["type"] = FieldChange(new=storage_type_list[StorageType.CLIENT])
        act.fields["title"] = FieldChange(new=st.title)
        self._queue_audit(act, st.id)
        return st.id

    def run(self) -> MigrationReport:
        self._preload_existing_maps()
        fallback_worker_id, owner_id, payment_type_id, _workers_by_norm = (
            self._ensure_actor_and_fallbacks()
        )
        rp_map, user_map, _ = self._sync_workers(fallback_worker_id)
        sup_map, fallback_sup_id = self._sync_suppliers()
        cat_map, fallback_cat_id = self._sync_categories()
        tpl_map = self._sync_catalog(cat_map, fallback_cat_id)
        wh_map, default_wh_id, tf_map, fallback_tf_id = self._sync_warehouses_and_tech_fields(
            fallback_worker_id, user_map
        )

        storage_types_by_id: Dict[int, int] = {
            sid: stype for sid, stype in self.session.exec(select(Storage.id, Storage.type)).all()
        }

        # Попередній кеш клієнтів (StorageType.CLIENT) із цільової БД для швидкої дедуплікації
        existing_clients = self.session.exec(
            select(Storage)
            .where(Storage.is_deleted == False)
            .where(Storage.type == StorageType.CLIENT)
        ).all()
        client_cache: Dict[str, Storage] = {}
        for c in existing_clients:
            client_cache[_norm_key(c.title)] = c
            self.storage_titles[c.id] = c.title
            storage_types_by_id[c.id] = StorageType.CLIENT

        # Попереднє завантаження існуючих Product і серійників цільової БД (ідемпотентність, дедуп і дельти)
        migrated_delta_shard_ids: Set[int] = {
            pid for (etype, _), pid in self.existing_maps.items() if etype == "delta_shard"
        }
        mapped_product_ids: Set[int] = {
            pid
            for (etype, _), pid in self.existing_maps.items()
            if etype in ("unit_wh", "unit_tf", "unit_out", "unit_tf_bulk", "unit_out_bulk", "tovar")
        }
        existing_products_by_id: Dict[int, Product] = {
            p.id: p for p in self.session.exec(select(Product)).all()
        }
        existing_live_serials: Set[str] = set()
        for pid, p in existing_products_by_id.items():
            if (
                not p.is_deleted
                and pid not in mapped_product_ids
                and pid not in migrated_delta_shard_ids
                and p.serial_number
                and _is_meaningful_serial(p.serial_number)
            ):
                existing_live_serials.add(p.serial_number.strip())

        serial_to_mapped_pids: Dict[str, Set[int]] = {}
        for pid in mapped_product_ids:
            p = existing_products_by_id.get(pid)
            if p is not None and p.serial_number and _is_meaningful_serial(p.serial_number):
                serial_to_mapped_pids.setdefault(p.serial_number.strip(), set()).add(pid)
        mapped_by_unique_serial: Dict[str, Product] = {
            sn: existing_products_by_id[next(iter(pids))]
            for sn, pids in serial_to_mapped_pids.items()
            if len(pids) == 1
        }

        prod_modified_product_ids: Set[int] = set()
        if mapped_product_ids:
            migrated_mov_ids: Set[int] = {
                pid
                for (etype, _), pid in self.existing_maps.items()
                if etype in ("mov_adm", "mov_iss", "mov_ci", "mov_ret", "mov_mov", "mov_wo", "mov_id")
            }
            edited_mov_rows = self.session.exec(
                select(AuditLog.record_id)
                .where(AuditLog.table_name.in_(MOVEMENT_AUDIT_TABLES))
                .where(AuditLog.action.in_(("update", "delete")))
            ).all()
            edited_mov_ids: Set[int] = {
                int(rid) for rid in edited_mov_rows if rid is not None and str(rid).isdigit()
            }
            mov_links = self.session.exec(
                select(MovementProducts.id_product, Movement.id, Movement.status)
                .join(
                    MovementProductsCatalog,
                    MovementProductsCatalog.id == MovementProducts.id_movement_product,
                )
                .join(Movement, Movement.id == MovementProductsCatalog.id_movement)
            ).all()
            for prod_id, mov_id, mov_status in mov_links:
                if prod_id in mapped_product_ids and (
                    mov_id not in migrated_mov_ids
                    or mov_status != MovementsStatus.CLOSED
                    or mov_id in edited_mov_ids
                ):
                    prod_modified_product_ids.add(prod_id)
            for p in existing_products_by_id.values():
                if (
                    p.id_parent is not None
                    and p.id_parent in mapped_product_ids
                    and p.id not in mapped_product_ids
                    and p.id not in migrated_delta_shard_ids
                ):
                    prod_modified_product_ids.add(p.id_parent)

        # Санітайзер та індексація `tovars` + `tovar_templates`
        tpl_raw_by_id = {int(tt["id"]): tt for tt in self.snap.tovar_templates}
        tovar_by_id: Dict[int, Dict[str, Any]] = {}
        sanitized_notes: Dict[int, str] = {}
        for t in self.snap.tovars:
            tid = int(t["id"])
            t_copy = dict(t)
            tt = tpl_raw_by_id.get(int(t["tovar_template_id"]))
            input_type = int(tt.get("input_type") or 0) if tt else 0
            sn = (t_copy.get("serial_number") or "").strip()
            price_val = float(t_copy.get("price") or 0.0)
            if input_type == 1 and price_val >= 1_000_000 and not sn:
                recovered_sn = str(int(round(price_val)))
                note = f"tovar#{tid}: штрихкод {price_val:.0f} перенесено з ціни в s/n, ціна=0.00"
                t_copy["serial_number"] = recovered_sn
                t_copy["price"] = 0.0
                sanitized_notes[tid] = note
                self.report.sanitized_tovars.append(
                    {
                        "tovar_id": tid,
                        "template": tt.get("name") if tt else "",
                        "recovered_serial": recovered_sn,
                        "original_price": price_val,
                    }
                )
            else:
                t_copy["serial_number"] = sn
                t_copy["price"] = price_val
            tovar_by_id[tid] = t_copy

        def _build_price_info(t_dict: Dict[str, Any]) -> Tuple[float, float, float, str]:
            orig = float(t_dict.get("price") or 0.0)
            currency = int(t_dict.get("currency") or 1)
            tdate = normalize_iso_date(t_dict.get("date"))
            if orig <= 0.0:
                return 0.0, 0.0, 0.0, ""
            if currency == 2:
                rate, rate_date = self.rates.get_rate(tdate)
                uah = round(orig * rate, 2)
                self.report.usd_tovars_converted += 1
                return orig, uah, rate, rate_date
            return orig, round(orig, 2), 0.0, ""

        # Індикатори активних серійників для дедуплікації Контуру В (Клієнти)
        wh_rows = [
            r
            for r in self.snap.warehouse_tovars
            if float(r.get("count") or 0.0) > 0.0 and int(r["tovar_id"]) in tovar_by_id
        ]
        tf_serial_rows: List[Dict[str, Any]] = []
        tf_bulk_rows: List[Dict[str, Any]] = []
        for r in self.snap.tech_field_tovars:
            if int(r.get("status") or 0) != 1:
                continue
            if float(r.get("count") or 0.0) <= 0.0:
                continue
            tid = int(r["tovar_id"])
            t_dict = tovar_by_id.get(tid)
            if t_dict is None:
                continue
            tt = tpl_raw_by_id.get(int(t_dict["tovar_template_id"]), {})
            if int(tt.get("input_type") or 0) == 1:
                tf_serial_rows.append(r)
            else:
                tf_bulk_rows.append(r)

        wh_serials: Set[str] = set()
        wh_tovar_ids: Set[int] = set()
        for r in wh_rows:
            tid = int(r["tovar_id"])
            t_dict = tovar_by_id[tid]
            tt = tpl_raw_by_id.get(int(t_dict["tovar_template_id"]), {})
            if int(tt.get("input_type") or 0) == 1:
                wh_tovar_ids.add(tid)
                sn = t_dict["serial_number"]
                if _is_meaningful_serial(sn):
                    wh_serials.add(sn)

        tf_serials: Set[str] = set()
        tf_tovar_ids: Set[int] = set()
        for r in tf_serial_rows:
            tid = int(r["tovar_id"])
            tf_tovar_ids.add(tid)
            sn = tovar_by_id[tid]["serial_number"]
            if _is_meaningful_serial(sn):
                tf_serials.add(sn)

        # Термінальні вибуття (SALE=1, WRITE_OFF=2) з out_tovars + відбір серійних і несерійних видач клієнтам (status=3)
        terminal_by_sn: Dict[str, str] = {}
        terminal_by_tovar: Dict[int, str] = {}
        terminal_out_rows: List[Dict[str, Any]] = []
        client_serial_rows_all: List[Dict[str, Any]] = []
        client_bulk_rows: List[Dict[str, Any]] = []
        for r in self.snap.out_tovars:
            tid = int(r["tovar_id"])
            t_dict = tovar_by_id.get(tid)
            if t_dict is None:
                continue
            tt = tpl_raw_by_id.get(int(t_dict["tovar_template_id"]), {})
            is_serial_tpl = int(tt.get("input_type") or 0) == 1
            st_val = int(r.get("status") or 0)
            odt = normalize_iso_date(r.get("date"))
            sn = t_dict["serial_number"]
            if st_val in (1, 2):
                terminal_out_rows.append(r)
                if is_serial_tpl:
                    if _is_meaningful_serial(sn):
                        if sn not in terminal_by_sn or odt > terminal_by_sn[sn]:
                            terminal_by_sn[sn] = odt
                    if tid not in terminal_by_tovar or odt > terminal_by_tovar[tid]:
                        terminal_by_tovar[tid] = odt
            elif st_val == 3:
                if is_serial_tpl:
                    if r.get("count") is None or float(r["count"]) > 0.0:
                        client_serial_rows_all.append(r)
                else:
                    if float(r.get("count") or 0.0) > 0.0:
                        client_bulk_rows.append(r)

        self.report.contour_c_total_serial_rows = len(client_serial_rows_all)

        # Контур В (серійні): беремо лише останню видачу на серійник і виключаємо перенесені на WH/TF або списані/продані
        latest_by_sn: Dict[str, Dict[str, Any]] = {}
        latest_no_sn_by_tid: Dict[int, Dict[str, Any]] = {}
        for r in client_serial_rows_all:
            tid = int(r["tovar_id"])
            sn = tovar_by_id[tid]["serial_number"]
            odt = normalize_iso_date(r.get("date"))
            rid = int(r["id"])
            if _is_meaningful_serial(sn):
                prev = latest_by_sn.get(sn)
                if prev is None or (odt, rid) > (normalize_iso_date(prev.get("date")), int(prev["id"])):
                    latest_by_sn[sn] = r
            else:
                prev = latest_no_sn_by_tid.get(tid)
                if prev is None or (odt, rid) > (normalize_iso_date(prev.get("date")), int(prev["id"])):
                    latest_no_sn_by_tid[tid] = r

        client_serial_rows: List[Dict[str, Any]] = []
        for sn, r in latest_by_sn.items():
            odt = normalize_iso_date(r.get("date"))
            if sn in wh_serials or sn in tf_serials:
                continue
            if sn in terminal_by_sn and terminal_by_sn[sn] >= odt:
                continue
            client_serial_rows.append(r)
        for tid, r in latest_no_sn_by_tid.items():
            odt = normalize_iso_date(r.get("date"))
            if tid in wh_tovar_ids or tid in tf_tovar_ids:
                continue
            if tid in terminal_by_tovar and terminal_by_tovar[tid] >= odt:
                continue
            client_serial_rows.append(r)
        client_serial_rows.sort(key=lambda x: int(x["id"]))

        self.report.contour_a_candidates = len(wh_rows)
        self.report.contour_b_serial_candidates = len(tf_serial_rows)
        self.report.contour_b_bulk_candidates = len(tf_bulk_rows)
        self.report.contour_b_candidates = len(tf_serial_rows) + len(tf_bulk_rows)
        self.report.contour_c_serial_candidates = len(client_serial_rows)
        self.report.contour_c_bulk_candidates = len(client_bulk_rows)
        self.report.contour_c_candidates = len(client_serial_rows) + len(client_bulk_rows)

        # Збір нових одиниць до перенесення + дельта-переходи для вже перенесених одиниць
        unit_specs: List[_UnitSpec] = []
        delta_job_buckets: Dict[Tuple[Any, ...], _MovementJob] = {}
        handled_existing_pids: Set[int] = set()

        def _find_existing_product(
            map_type: str, row_id: int, tid: int, sn: str, *, is_uniq: bool
        ) -> Optional[Product]:
            mapped_pid = self.existing_maps.get((map_type, str(row_id)))
            if mapped_pid is not None and mapped_pid in existing_products_by_id:
                return existing_products_by_id[mapped_pid]
            if is_uniq:
                tovar_pid = self.existing_maps.get(("tovar", str(tid)))
                if tovar_pid is not None and tovar_pid in existing_products_by_id:
                    return existing_products_by_id[tovar_pid]
                if _is_meaningful_serial(sn):
                    prod_by_sn = mapped_by_unique_serial.get(sn.strip())
                    if prod_by_sn is not None:
                        return prod_by_sn
            return None

        def _add_delta_job_item(
            *,
            date: str,
            priority: int,
            mtype: int,
            map_entity_type: str,
            src_id: Optional[int],
            dst_id: Optional[int],
            recipient_id: Optional[int] = None,
            contract_number: str = "",
            installation_address: str = "",
            comment: str,
            item: _DeltaItem,
        ) -> None:
            bucket_key = (
                date,
                priority,
                mtype,
                src_id,
                dst_id,
                recipient_id,
                contract_number,
                installation_address,
                comment,
            )
            job = delta_job_buckets.get(bucket_key)
            if job is None:
                job_key = f"{date}:{mtype}:{src_id}:{dst_id}:{recipient_id or 0}:{item.product.id}"
                job = _MovementJob(
                    date=date,
                    priority=priority,
                    sort_key=job_key,
                    mtype=mtype,
                    map_entity_type=map_entity_type,
                    map_key=job_key,
                    storage_src_id=src_id,
                    storage_dst_id=dst_id,
                    recipient_id=recipient_id,
                    contract_number=contract_number,
                    installation_address=installation_address,
                    comment=comment,
                )
                delta_job_buckets[bucket_key] = job
            job.delta_items.append(item)

        def _has_serial_collision(sn: str, contour: str, row_id: int, tpl_name: str) -> bool:
            if _is_meaningful_serial(sn) and sn in existing_live_serials:
                self.report.skipped_existing_serials.append(
                    {
                        "contour": contour,
                        "legacy_row_id": row_id,
                        "serial_number": sn,
                        "template": tpl_name,
                    }
                )
                return True
            return False

        # А. Склад
        for r in wh_rows:
            rid = int(r["id"])
            tid = int(r["tovar_id"])
            t_dict = tovar_by_id[tid]
            cat_obj = tpl_map[int(t_dict["tovar_template_id"])]
            sn = t_dict["serial_number"]
            raw_wid = r.get("warehouse_id")
            wh_id = wh_map.get(int(raw_wid)) if raw_wid is not None else default_wh_id
            if wh_id is None:
                wh_id = default_wh_id

            existing_p = _find_existing_product("unit_wh", rid, tid, sn, is_uniq=bool(cat_obj.uniq))
            if existing_p is not None:
                if existing_p.id in handled_existing_pids:
                    self.report.skipped_already_mapped += 1
                    continue
                handled_existing_pids.add(existing_p.id)
                self._record_map("unit_wh", str(rid), existing_p.id, details=f"A:{cat_obj.id}")
                if cat_obj.uniq:
                    self._record_map("tovar", str(tid), existing_p.id, details=f"A:{cat_obj.id}")
                if existing_p.id in prod_modified_product_ids or existing_p.is_deleted:
                    self.report.skipped_prod_modified_units += 1
                    continue

                ev_date = max(
                    normalize_iso_date(r.get("updated_at") or r.get("date")),
                    normalize_iso_date(t_dict.get("date")),
                )
                relocated = False
                bulk_adjusted = False
                if existing_p.id_storage != wh_id:
                    src_type = storage_types_by_id.get(existing_p.id_storage)
                    if src_type in (
                        StorageType.TECHNICAL_SITE,
                        StorageType.CLIENT,
                        StorageType.DEPARTMENT,
                    ):
                        _add_delta_job_item(
                            date=ev_date,
                            priority=1,
                            mtype=MovementsType.RETURN,
                            map_entity_type="mov_ret",
                            src_id=existing_p.id_storage,
                            dst_id=wh_id,
                            comment="Дельта-міграція: повернення ТМЦ на склад.",
                            item=_DeltaItem(
                                product=existing_p,
                                catalog_id=existing_p.id_product_catalog,
                                catalog_title=cat_obj.title,
                                update_storage=True,
                            ),
                        )
                    else:
                        _add_delta_job_item(
                            date=ev_date,
                            priority=1,
                            mtype=MovementsType.MOVEMENT,
                            map_entity_type="mov_mov",
                            src_id=existing_p.id_storage,
                            dst_id=wh_id,
                            comment="Дельта-міграція: переміщення ТМЦ між складами.",
                            item=_DeltaItem(
                                product=existing_p,
                                catalog_id=existing_p.id_product_catalog,
                                catalog_title=cat_obj.title,
                                update_storage=True,
                            ),
                        )
                    self.report.delta_relocated += 1
                    relocated = True

                if cat_obj.divisible and cat_obj.no_fixed_capacity:
                    cur_qty = round(float(existing_p.count or 0.0), 6)
                    new_qty = round(float(r["count"]), 6)
                    if 0 < new_qty < cur_qty - 1e-6:
                        delta_qty = round(cur_qty - new_qty, 6)
                        shard = Product(
                            serial_number=existing_p.serial_number,
                            id_product_catalog=existing_p.id_product_catalog,
                            id_storage=wh_id,
                            id_owner=existing_p.id_owner,
                            id_parent=existing_p.id,
                            count=delta_qty,
                            is_deleted=True,
                            excluded_from_accounting=True,
                            price=None,
                        )
                        existing_p.count = new_qty
                        self.session.add(existing_p)
                        self.session.add(shard)
                        self.session.flush()
                        self._record_map(
                            "delta_shard",
                            str(shard.id),
                            shard.id,
                            details=f"split:{existing_p.id}",
                        )
                        _add_delta_job_item(
                            date=ev_date,
                            priority=4,
                            mtype=MovementsType.WRITE_OFF,
                            map_entity_type="mov_wo",
                            src_id=wh_id,
                            dst_id=None,
                            comment=(
                                f"Дельта-міграція: часткове витрачання партії "
                                f"(-{format_amount(delta_qty)} {cat_obj.unit})."
                            ),
                            item=_DeltaItem(
                                product=shard,
                                catalog_id=existing_p.id_product_catalog,
                                catalog_title=cat_obj.title,
                                qty_display=delta_qty,
                                mark_deleted=True,
                            ),
                        )
                        self.report.delta_bulk_adjusted += 1
                        bulk_adjusted = True

                if not relocated and not bulk_adjusted:
                    self.report.skipped_already_mapped += 1
                continue

            if _has_serial_collision(sn, "A", rid, cat_obj.title):
                continue

            orig_p, uah_p, drate, rdate = _build_price_info(t_dict)
            raw_sup_id = t_dict.get("supplier_id")
            sup_id = sup_map.get(int(raw_sup_id), fallback_sup_id) if raw_sup_id is not None else fallback_sup_id

            qty = float(r["count"]) if cat_obj.divisible else 1.0
            unit_specs.append(
                _UnitSpec(
                    contour="A",
                    map_entity_type="unit_wh",
                    legacy_row_id=rid,
                    tovar_id=tid,
                    tovar_date=normalize_iso_date(t_dict.get("date")),
                    supplier_id=sup_id,
                    currency=int(t_dict.get("currency") or 1),
                    unit_price_orig=orig_p,
                    unit_price_uah=uah_p,
                    dollar_rate=drate,
                    rate_date=rdate,
                    catalog_id=cat_obj.id,
                    catalog_title=cat_obj.title,
                    catalog_unit=cat_obj.unit,
                    catalog_divisible=bool(cat_obj.divisible),
                    catalog_uniq=bool(cat_obj.uniq),
                    catalog_no_fixed_capacity=bool(cat_obj.no_fixed_capacity),
                    catalog_capacity=float(cat_obj.capacity or 0.0),
                    serial_number=sn if cat_obj.uniq else "",
                    qty=qty,
                    warehouse_storage_id=wh_id,
                    target_storage_id=wh_id,
                    remark=_norm_ws(r.get("remark") or t_dict.get("remark")),
                    sanitized_note=sanitized_notes.get(tid, ""),
                )
            )
            self.report.contour_a_migrated += 1
            if cat_obj.uniq:
                self.report.contour_a_serial_migrated += 1
            else:
                self.report.contour_a_bulk_migrated += 1

        # Б1. Техплощадки (серійні)
        for r in tf_serial_rows:
            rid = int(r["id"])
            tid = int(r["tovar_id"])
            t_dict = tovar_by_id[tid]
            cat_obj = tpl_map[int(t_dict["tovar_template_id"])]
            sn = t_dict["serial_number"]
            raw_tf_id = r.get("tech_field_id")
            tf_id = tf_map.get(int(raw_tf_id)) if raw_tf_id is not None else None
            if tf_id is None:
                tf_id = fallback_tf_id
                self.report.orphan_tech_field_rows += 1
            raw_rp_id = r.get("responsible_person_id")
            rec_id = rp_map.get(int(raw_rp_id), fallback_worker_id) if raw_rp_id is not None else fallback_worker_id
            tdate = normalize_iso_date(t_dict.get("date"))
            idate = max(normalize_iso_date(r.get("date"), tdate), tdate)

            existing_p = _find_existing_product("unit_tf", rid, tid, sn, is_uniq=True)
            if existing_p is not None:
                if existing_p.id in handled_existing_pids:
                    self.report.skipped_already_mapped += 1
                    continue
                handled_existing_pids.add(existing_p.id)
                self._record_map("unit_tf", str(rid), existing_p.id, details=f"B:{cat_obj.id}")
                self._record_map("tovar", str(tid), existing_p.id, details=f"B:{cat_obj.id}")
                if existing_p.id in prod_modified_product_ids or existing_p.is_deleted:
                    self.report.skipped_prod_modified_units += 1
                    continue
                if existing_p.id_storage == tf_id:
                    self.report.skipped_already_mapped += 1
                    continue

                src_type = storage_types_by_id.get(existing_p.id_storage)
                if src_type == StorageType.WAREHOUSE:
                    _add_delta_job_item(
                        date=idate,
                        priority=2,
                        mtype=MovementsType.ISSUE,
                        map_entity_type="mov_iss",
                        src_id=existing_p.id_storage,
                        dst_id=tf_id,
                        recipient_id=rec_id,
                        comment="Дельта-міграція: видача ТМЦ на техплощадку.",
                        item=_DeltaItem(
                            product=existing_p,
                            catalog_id=existing_p.id_product_catalog,
                            catalog_title=cat_obj.title,
                            update_storage=True,
                        ),
                    )
                else:
                    _add_delta_job_item(
                        date=idate,
                        priority=1,
                        mtype=MovementsType.RETURN,
                        map_entity_type="mov_ret",
                        src_id=existing_p.id_storage,
                        dst_id=default_wh_id,
                        comment="Дельта-міграція: повернення ТМЦ на склад перед перевидачею.",
                        item=_DeltaItem(
                            product=existing_p,
                            catalog_id=existing_p.id_product_catalog,
                            catalog_title=cat_obj.title,
                            update_storage=True,
                        ),
                    )
                    _add_delta_job_item(
                        date=idate,
                        priority=2,
                        mtype=MovementsType.ISSUE,
                        map_entity_type="mov_iss",
                        src_id=default_wh_id,
                        dst_id=tf_id,
                        recipient_id=rec_id,
                        comment="Дельта-міграція: видача ТМЦ на техплощадку.",
                        item=_DeltaItem(
                            product=existing_p,
                            catalog_id=existing_p.id_product_catalog,
                            catalog_title=cat_obj.title,
                            update_storage=True,
                        ),
                    )
                self.report.delta_relocated += 1
                continue

            if _has_serial_collision(sn, "B", rid, cat_obj.title):
                continue

            orig_p, uah_p, drate, rdate = _build_price_info(t_dict)
            raw_sup_id = t_dict.get("supplier_id")
            sup_id = sup_map.get(int(raw_sup_id), fallback_sup_id) if raw_sup_id is not None else fallback_sup_id

            unit_specs.append(
                _UnitSpec(
                    contour="B",
                    map_entity_type="unit_tf",
                    legacy_row_id=rid,
                    tovar_id=tid,
                    tovar_date=tdate,
                    supplier_id=sup_id,
                    currency=int(t_dict.get("currency") or 1),
                    unit_price_orig=orig_p,
                    unit_price_uah=uah_p,
                    dollar_rate=drate,
                    rate_date=rdate,
                    catalog_id=cat_obj.id,
                    catalog_title=cat_obj.title,
                    catalog_unit=cat_obj.unit,
                    catalog_divisible=bool(cat_obj.divisible),
                    catalog_uniq=bool(cat_obj.uniq),
                    catalog_no_fixed_capacity=bool(cat_obj.no_fixed_capacity),
                    catalog_capacity=float(cat_obj.capacity or 0.0),
                    serial_number=sn,
                    qty=1.0,
                    warehouse_storage_id=default_wh_id,
                    target_storage_id=tf_id,
                    issue_date=idate,
                    recipient_worker_id=rec_id,
                    remark=_clean_legacy_remark(r.get("remark") or t_dict.get("remark")),
                    sanitized_note=sanitized_notes.get(tid, ""),
                )
            )
            self.report.contour_b_serial_migrated += 1
            self.report.contour_b_migrated += 1

        # Б2. Техплощадки (несерійні партії: поштучно кожен рядок видачі, без запису "tovar")
        for r in tf_bulk_rows:
            rid = int(r["id"])
            if ("unit_tf_bulk", str(rid)) in self.existing_maps:
                self.report.skipped_already_mapped += 1
                continue

            tid = int(r["tovar_id"])
            t_dict = tovar_by_id[tid]
            cat_obj = tpl_map[int(t_dict["tovar_template_id"])]
            raw_tf_id = r.get("tech_field_id")
            tf_id = tf_map.get(int(raw_tf_id)) if raw_tf_id is not None else None
            if tf_id is None:
                tf_id = fallback_tf_id
                self.report.orphan_tech_field_rows += 1
            raw_rp_id = r.get("responsible_person_id")
            rec_id = rp_map.get(int(raw_rp_id), fallback_worker_id) if raw_rp_id is not None else fallback_worker_id
            tdate = normalize_iso_date(t_dict.get("date"))
            idate = max(normalize_iso_date(r.get("date"), tdate), tdate)

            orig_p, uah_p, drate, rdate = _build_price_info(t_dict)
            raw_sup_id = t_dict.get("supplier_id")
            sup_id = sup_map.get(int(raw_sup_id), fallback_sup_id) if raw_sup_id is not None else fallback_sup_id

            unit_specs.append(
                _UnitSpec(
                    contour="B",
                    map_entity_type="unit_tf_bulk",
                    legacy_row_id=rid,
                    tovar_id=tid,
                    tovar_date=tdate,
                    supplier_id=sup_id,
                    currency=int(t_dict.get("currency") or 1),
                    unit_price_orig=orig_p,
                    unit_price_uah=uah_p,
                    dollar_rate=drate,
                    rate_date=rdate,
                    catalog_id=cat_obj.id,
                    catalog_title=cat_obj.title,
                    catalog_unit=cat_obj.unit,
                    catalog_divisible=bool(cat_obj.divisible),
                    catalog_uniq=bool(cat_obj.uniq),
                    catalog_no_fixed_capacity=bool(cat_obj.no_fixed_capacity),
                    catalog_capacity=float(cat_obj.capacity or 0.0),
                    serial_number="",
                    qty=float(r["count"]),
                    warehouse_storage_id=default_wh_id,
                    target_storage_id=tf_id,
                    issue_date=idate,
                    recipient_worker_id=rec_id,
                    remark=_clean_legacy_remark(r.get("remark")),
                    tovar_remark=_clean_legacy_remark(t_dict.get("remark")),
                    sanitized_note=sanitized_notes.get(tid, ""),
                    is_bulk_issue=True,
                )
            )
            self.report.contour_b_bulk_migrated += 1
            self.report.contour_b_migrated += 1

        # В1. Клієнти (активні серійні)
        for r in client_serial_rows:
            rid = int(r["id"])
            tid = int(r["tovar_id"])
            t_dict = tovar_by_id[tid]
            cat_obj = tpl_map[int(t_dict["tovar_template_id"])]
            sn = t_dict["serial_number"]
            client_st_id = self._get_or_create_client(
                r.get("client_name"), r.get("address"), fallback_worker_id, client_cache
            )
            storage_types_by_id[client_st_id] = StorageType.CLIENT
            raw_uid = r.get("user_id")
            rec_id = user_map.get(int(raw_uid), fallback_worker_id) if raw_uid is not None else fallback_worker_id
            tdate = normalize_iso_date(t_dict.get("date"))
            odate = max(normalize_iso_date(r.get("date"), tdate), tdate)
            contract_num = _norm_ws(r.get("agreement_number"))
            inst_addr = _norm_ws(r.get("address"))

            existing_p = _find_existing_product("unit_out", rid, tid, sn, is_uniq=True)
            if existing_p is not None:
                if existing_p.id in handled_existing_pids:
                    self.report.skipped_already_mapped += 1
                    continue
                handled_existing_pids.add(existing_p.id)
                self._record_map("unit_out", str(rid), existing_p.id, details=f"C:{cat_obj.id}")
                self._record_map("tovar", str(tid), existing_p.id, details=f"C:{cat_obj.id}")
                if existing_p.id in prod_modified_product_ids or existing_p.is_deleted:
                    self.report.skipped_prod_modified_units += 1
                    continue
                if existing_p.id_storage == client_st_id:
                    self.report.skipped_already_mapped += 1
                    continue

                src_type = storage_types_by_id.get(existing_p.id_storage)
                if src_type == StorageType.WAREHOUSE:
                    _add_delta_job_item(
                        date=odate,
                        priority=3,
                        mtype=MovementsType.CLIENT_ISSUE,
                        map_entity_type="mov_ci",
                        src_id=existing_p.id_storage,
                        dst_id=client_st_id,
                        recipient_id=rec_id,
                        contract_number=contract_num,
                        installation_address=inst_addr,
                        comment="Дельта-міграція: видача обладнання клієнту.",
                        item=_DeltaItem(
                            product=existing_p,
                            catalog_id=existing_p.id_product_catalog,
                            catalog_title=cat_obj.title,
                            update_storage=True,
                        ),
                    )
                else:
                    _add_delta_job_item(
                        date=odate,
                        priority=1,
                        mtype=MovementsType.RETURN,
                        map_entity_type="mov_ret",
                        src_id=existing_p.id_storage,
                        dst_id=default_wh_id,
                        comment="Дельта-міграція: повернення ТМЦ на склад перед передачею клієнту.",
                        item=_DeltaItem(
                            product=existing_p,
                            catalog_id=existing_p.id_product_catalog,
                            catalog_title=cat_obj.title,
                            update_storage=True,
                        ),
                    )
                    _add_delta_job_item(
                        date=odate,
                        priority=3,
                        mtype=MovementsType.CLIENT_ISSUE,
                        map_entity_type="mov_ci",
                        src_id=default_wh_id,
                        dst_id=client_st_id,
                        recipient_id=rec_id,
                        contract_number=contract_num,
                        installation_address=inst_addr,
                        comment="Дельта-міграція: видача обладнання клієнту.",
                        item=_DeltaItem(
                            product=existing_p,
                            catalog_id=existing_p.id_product_catalog,
                            catalog_title=cat_obj.title,
                            update_storage=True,
                        ),
                    )
                self.report.delta_relocated += 1
                continue

            if _has_serial_collision(sn, "C", rid, cat_obj.title):
                continue

            orig_p, uah_p, drate, rdate = _build_price_info(t_dict)
            raw_sup_id = t_dict.get("supplier_id")
            sup_id = sup_map.get(int(raw_sup_id), fallback_sup_id) if raw_sup_id is not None else fallback_sup_id

            unit_specs.append(
                _UnitSpec(
                    contour="C",
                    map_entity_type="unit_out",
                    legacy_row_id=rid,
                    tovar_id=tid,
                    tovar_date=tdate,
                    supplier_id=sup_id,
                    currency=int(t_dict.get("currency") or 1),
                    unit_price_orig=orig_p,
                    unit_price_uah=uah_p,
                    dollar_rate=drate,
                    rate_date=rdate,
                    catalog_id=cat_obj.id,
                    catalog_title=cat_obj.title,
                    catalog_unit=cat_obj.unit,
                    catalog_divisible=bool(cat_obj.divisible),
                    catalog_uniq=bool(cat_obj.uniq),
                    catalog_no_fixed_capacity=bool(cat_obj.no_fixed_capacity),
                    catalog_capacity=float(cat_obj.capacity or 0.0),
                    serial_number=sn,
                    qty=1.0,
                    warehouse_storage_id=default_wh_id,
                    target_storage_id=client_st_id,
                    issue_date=odate,
                    recipient_worker_id=rec_id,
                    contract_number=contract_num,
                    installation_address=inst_addr,
                    remark=_clean_legacy_remark(r.get("remark") or t_dict.get("remark")),
                    sanitized_note=sanitized_notes.get(tid, ""),
                )
            )
            self.report.contour_c_serial_migrated += 1
            self.report.contour_c_migrated += 1

        # В2. Клієнти (несерійні партії: усі рядки status=3 із count>0 без серійної фільтрації)
        for r in client_bulk_rows:
            rid = int(r["id"])
            if ("unit_out_bulk", str(rid)) in self.existing_maps:
                self.report.skipped_already_mapped += 1
                continue

            tid = int(r["tovar_id"])
            t_dict = tovar_by_id[tid]
            cat_obj = tpl_map[int(t_dict["tovar_template_id"])]
            client_st_id = self._get_or_create_client(
                r.get("client_name"), r.get("address"), fallback_worker_id, client_cache
            )
            storage_types_by_id[client_st_id] = StorageType.CLIENT
            raw_wid = r.get("warehouse_id")
            wh_id = wh_map.get(int(raw_wid)) if raw_wid is not None else default_wh_id
            if wh_id is None:
                wh_id = default_wh_id
            raw_uid = r.get("user_id")
            rec_id = user_map.get(int(raw_uid), fallback_worker_id) if raw_uid is not None else fallback_worker_id
            tdate = normalize_iso_date(t_dict.get("date"))
            odate = max(normalize_iso_date(r.get("date"), tdate), tdate)
            contract_num = _norm_ws(r.get("agreement_number"))
            inst_addr = _norm_ws(r.get("address"))
            proj_num = _norm_ws(r.get("project_number"))

            orig_p, uah_p, drate, rdate = _build_price_info(t_dict)
            raw_sup_id = t_dict.get("supplier_id")
            sup_id = sup_map.get(int(raw_sup_id), fallback_sup_id) if raw_sup_id is not None else fallback_sup_id

            unit_specs.append(
                _UnitSpec(
                    contour="C",
                    map_entity_type="unit_out_bulk",
                    legacy_row_id=rid,
                    tovar_id=tid,
                    tovar_date=tdate,
                    supplier_id=sup_id,
                    currency=int(t_dict.get("currency") or 1),
                    unit_price_orig=orig_p,
                    unit_price_uah=uah_p,
                    dollar_rate=drate,
                    rate_date=rdate,
                    catalog_id=cat_obj.id,
                    catalog_title=cat_obj.title,
                    catalog_unit=cat_obj.unit,
                    catalog_divisible=bool(cat_obj.divisible),
                    catalog_uniq=bool(cat_obj.uniq),
                    catalog_no_fixed_capacity=bool(cat_obj.no_fixed_capacity),
                    catalog_capacity=float(cat_obj.capacity or 0.0),
                    serial_number="",
                    qty=float(r["count"]),
                    warehouse_storage_id=wh_id,
                    target_storage_id=client_st_id,
                    issue_date=odate,
                    recipient_worker_id=rec_id,
                    contract_number=contract_num,
                    installation_address=inst_addr,
                    remark=_clean_legacy_remark(r.get("remark")),
                    tovar_remark=_clean_legacy_remark(t_dict.get("remark")),
                    project_number=proj_num,
                    sanitized_note=sanitized_notes.get(tid, ""),
                    is_bulk_issue=True,
                )
            )
            self.report.contour_c_bulk_migrated += 1
            self.report.contour_c_migrated += 1

        # Г. Термінальні вибуття для раніше перенесених позицій, які зникли з активних контурів
        if mapped_product_ids:
            terminal_out_sorted = sorted(
                terminal_out_rows,
                key=lambda r: (normalize_iso_date(r.get("date")), int(r["id"])),
                reverse=True,
            )
            for r in terminal_out_sorted:
                rid = int(r["id"])
                tid = int(r["tovar_id"])
                t_dict = tovar_by_id.get(tid)
                if t_dict is None:
                    continue
                tt = tpl_raw_by_id.get(int(t_dict["tovar_template_id"]), {})
                is_uniq = int(tt.get("input_type") or 0) == 1
                sn = t_dict["serial_number"]
                existing_p = _find_existing_product("unit_out", rid, tid, sn, is_uniq=is_uniq)
                if existing_p is None or existing_p.is_deleted or existing_p.id in handled_existing_pids:
                    continue
                if existing_p.id in prod_modified_product_ids:
                    handled_existing_pids.add(existing_p.id)
                    self.report.skipped_prod_modified_units += 1
                    continue
                handled_existing_pids.add(existing_p.id)
                odt = normalize_iso_date(r.get("date"))
                cat_title = self.catalog_titles.get(
                    existing_p.id_product_catalog, str(existing_p.id_product_catalog)
                )
                src_type = storage_types_by_id.get(existing_p.id_storage)
                wo_wh_id = existing_p.id_storage if src_type == StorageType.WAREHOUSE else default_wh_id
                if src_type != StorageType.WAREHOUSE:
                    _add_delta_job_item(
                        date=odt,
                        priority=1,
                        mtype=MovementsType.RETURN,
                        map_entity_type="mov_ret",
                        src_id=existing_p.id_storage,
                        dst_id=wo_wh_id,
                        comment="Дельта-міграція: повернення на склад для списання.",
                        item=_DeltaItem(
                            product=existing_p,
                            catalog_id=existing_p.id_product_catalog,
                            catalog_title=cat_title,
                            update_storage=True,
                        ),
                    )
                reason = "продаж" if int(r.get("status") or 0) == 1 else "списання"
                _add_delta_job_item(
                    date=odt,
                    priority=4,
                    mtype=MovementsType.WRITE_OFF,
                    map_entity_type="mov_wo",
                    src_id=wo_wh_id,
                    dst_id=None,
                    comment=f"Дельта-міграція: вибуття ({reason}) у старому складі.",
                    item=_DeltaItem(
                        product=existing_p,
                        catalog_id=existing_p.id_product_catalog,
                        catalog_title=cat_title,
                        mark_deleted=True,
                    ),
                )
                self.report.delta_written_off += 1

            for r in self.snap.warehouse_tovars:
                if float(r.get("count") or 0.0) > 0.0:
                    continue
                rid = int(r["id"])
                mapped_pid = self.existing_maps.get(("unit_wh", str(rid)))
                if mapped_pid is None:
                    continue
                existing_p = existing_products_by_id.get(mapped_pid)
                if existing_p is None or existing_p.is_deleted or existing_p.id in handled_existing_pids:
                    continue
                handled_existing_pids.add(existing_p.id)
                if existing_p.id in prod_modified_product_ids:
                    self.report.skipped_prod_modified_units += 1
                    continue
                wdate = normalize_iso_date(r.get("updated_at") or r.get("date"))
                cat_title = self.catalog_titles.get(
                    existing_p.id_product_catalog, str(existing_p.id_product_catalog)
                )
                src_type = storage_types_by_id.get(existing_p.id_storage)
                wo_wh_id = existing_p.id_storage if src_type == StorageType.WAREHOUSE else default_wh_id
                if src_type != StorageType.WAREHOUSE:
                    _add_delta_job_item(
                        date=wdate,
                        priority=1,
                        mtype=MovementsType.RETURN,
                        map_entity_type="mov_ret",
                        src_id=existing_p.id_storage,
                        dst_id=wo_wh_id,
                        comment="Дельта-міграція: повернення на склад для списання.",
                        item=_DeltaItem(
                            product=existing_p,
                            catalog_id=existing_p.id_product_catalog,
                            catalog_title=cat_title,
                            update_storage=True,
                        ),
                    )
                _add_delta_job_item(
                    date=wdate,
                    priority=4,
                    mtype=MovementsType.WRITE_OFF,
                    map_entity_type="mov_wo",
                    src_id=wo_wh_id,
                    dst_id=None,
                    comment="Дельта-міграція: нульовий залишок позиції на складі.",
                    item=_DeltaItem(
                        product=existing_p,
                        catalog_id=existing_p.id_product_catalog,
                        catalog_title=cat_title,
                        mark_deleted=True,
                    ),
                )
                self.report.delta_written_off += 1

        # Формуємо об'єкти Product (спочатку лежать на складі; id_storage оновлюється при виконанні рухів у хронологічному порядку).
        # Якщо несерійний рядок (is_bulk_issue=True) посилається на неподільну картку ProductCatalog
        # (конфліктний дубль шаблонів input_type=0 + input_type=1 на проді), розгортаємо ціле count=N у N одиниць Product(count=1.0).
        products_by_unit_key: Dict[Tuple[str, int], List[Product]] = {}
        new_products: List[Product] = []
        for u in unit_specs:
            if (
                u.is_bulk_issue
                and not u.catalog_divisible
                and u.qty >= 1.0
                and abs(u.qty - round(u.qty)) < 1e-6
            ):
                n_units = int(round(u.qty))
                prods = [
                    Product(
                        serial_number="",
                        id_product_catalog=u.catalog_id,
                        id_storage=u.warehouse_storage_id,
                        id_owner=owner_id,
                        count=1.0,
                        is_deleted=False,
                        excluded_from_accounting=True,
                        price=None,
                    )
                    for _ in range(n_units)
                ]
            else:
                prods = [
                    Product(
                        serial_number=u.serial_number,
                        id_product_catalog=u.catalog_id,
                        id_storage=u.warehouse_storage_id,
                        id_owner=owner_id,
                        count=u.qty,
                        is_deleted=False,
                        excluded_from_accounting=True,
                        price=None,
                    )
                ]
            new_products.extend(prods)
            products_by_unit_key[(u.map_entity_type, u.legacy_row_id)] = prods

        if new_products:
            self.session.add_all(new_products)
            self.session.flush()
        self.report.products_created = len(new_products)

        for u in unit_specs:
            prods = products_by_unit_key[(u.map_entity_type, u.legacy_row_id)]
            self._record_map(
                u.map_entity_type,
                str(u.legacy_row_id),
                prods[0].id,
                details=f"{u.contour}:{u.catalog_id}",
            )
            for idx in range(1, len(prods)):
                self._record_map(
                    u.map_entity_type,
                    f"{u.legacy_row_id}#{idx}",
                    prods[idx].id,
                    details=f"{u.contour}:{u.catalog_id}",
                )
            if u.catalog_uniq and not u.is_bulk_issue:
                self._record_map(
                    "tovar",
                    str(u.tovar_id),
                    prods[0].id,
                    details=f"{u.contour}:{u.catalog_id}",
                )

        # Групування рухів
        jobs: List[_MovementJob] = []

        def _append_admission_pricing_comments(
            comments: List[str], tdate: str, currency: int, group_units: List[_UnitSpec]
        ) -> float:
            dollar_rate = 0.0
            if currency == 2:
                usd_rates = sorted({u.dollar_rate for u in group_units if u.dollar_rate > 0})
                if usd_rates:
                    dollar_rate = usd_rates[0]
                    comments.append(f"Конвертація USD → UAH за курсом НБУ {dollar_rate:.4f} на {tdate}.")
                usd_items = [
                    f"{u.catalog_title} ({u.unit_price_orig:.2f} USD = {u.unit_price_uah:.2f} грн/{u.catalog_unit})"
                    for u in group_units
                    if u.unit_price_orig > 0
                ]
                if usd_items:
                    preview = "; ".join(usd_items[:5])
                    if len(usd_items) > 5:
                        preview += f" та ще {len(usd_items) - 5}"
                    comments.append(f"Позиції в USD: {preview}.")

            bulk_notes = [
                f"{u.catalog_title}: {format_amount(u.qty)} {u.catalog_unit} × {u.unit_price_uah:.2f} грн/{u.catalog_unit}"
                for u in group_units
                if len(products_by_unit_key[(u.map_entity_type, u.legacy_row_id)]) == 1
                and (u.catalog_divisible or u.is_bulk_issue)
                and u.qty != 1.0
                and u.unit_price_uah > 0
            ]
            if not bulk_notes:
                bulk_notes = [
                    f"{u.catalog_title}: {format_amount(u.qty)} {u.catalog_unit} × {u.unit_price_uah:.2f} грн/{u.catalog_unit}"
                    for u in group_units
                    if u.catalog_divisible and u.catalog_no_fixed_capacity and u.unit_price_uah > 0
                ]
            if bulk_notes:
                preview = "; ".join(bulk_notes[:5])
                if len(bulk_notes) > 5:
                    preview += f" та ще {len(bulk_notes) - 5}"
                comments.append(f"Розрахунок партій: {preview}.")

            san_notes = [u.sanitized_note for u in group_units if u.sanitized_note]
            if san_notes:
                comments.append("Санітайзер: " + "; ".join(san_notes) + ".")
            return dollar_rate

        # 1a) ADMISSION для Контуру А та серійних позицій Б/В — групуються по (tovar_date, warehouse_storage_id, supplier_id, currency)
        adm_groups: Dict[Tuple[str, int, int, int], List[_UnitSpec]] = {}
        # 1b) ADMISSION для несерійних видач Контурів Б/В — групуються по вихідній прихідній партії (tovar_id, warehouse_storage_id)
        bulk_adm_groups: Dict[Tuple[int, int], List[_UnitSpec]] = {}
        for u in unit_specs:
            if u.is_bulk_issue:
                bulk_adm_groups.setdefault((u.tovar_id, u.warehouse_storage_id), []).append(u)
            else:
                adm_groups.setdefault(
                    (u.tovar_date, u.warehouse_storage_id, u.supplier_id, u.currency), []
                ).append(u)

        for (tdate, wh_id, sup_id, currency), group_units in adm_groups.items():
            comments: List[str] = ["Перенесено зі старого складу."]
            dollar_rate = _append_admission_pricing_comments(comments, tdate, currency, group_units)
            key_str = f"{tdate}:{wh_id}:{sup_id}:{currency}:{min(u.legacy_row_id for u in group_units)}"
            jobs.append(
                _MovementJob(
                    date=tdate,
                    priority=0,
                    sort_key=key_str,
                    mtype=MovementsType.ADMISSION,
                    map_entity_type="mov_adm",
                    map_key=key_str,
                    storage_dst_id=wh_id,
                    supplier_id=sup_id,
                    payment_type_id=payment_type_id,
                    dollar_rate=dollar_rate,
                    comment=" ".join(comments),
                    unit_specs=group_units,
                )
            )

        for (tid, wh_id), group_units in bulk_adm_groups.items():
            first_u = group_units[0]
            tdate = first_u.tovar_date
            sup_id = first_u.supplier_id
            currency = first_u.currency
            comments = [f"Перенесено зі старого складу (партія tovar#{tid})."]
            if first_u.tovar_remark:
                comments.append(_ensure_period(f"Примітка партії: {first_u.tovar_remark}"))
            dollar_rate = _append_admission_pricing_comments(comments, tdate, currency, group_units)
            key_str = f"bulk_tovar:{tid}:{wh_id}"
            sort_str = f"{tdate}:bulk_tovar:{tid:09d}:{wh_id}"
            jobs.append(
                _MovementJob(
                    date=tdate,
                    priority=0,
                    sort_key=sort_str,
                    mtype=MovementsType.ADMISSION,
                    map_entity_type="mov_adm",
                    map_key=key_str,
                    storage_dst_id=wh_id,
                    supplier_id=sup_id,
                    payment_type_id=payment_type_id,
                    dollar_rate=dollar_rate,
                    comment=" ".join(comments),
                    unit_specs=group_units,
                )
            )

        # 2) ISSUE (Контур Б: техплощадки — серійні групуються за шапкою, несерійні створюються 1-до-1 на рядок)
        iss_groups: Dict[Tuple[str, int, int, int], List[_UnitSpec]] = {}
        for u in unit_specs:
            if u.contour != "B":
                continue
            idate = u.issue_date or u.tovar_date
            rec_id = u.recipient_worker_id or fallback_worker_id
            if u.is_bulk_issue:
                key_str = f"bulk_tf:{u.legacy_row_id}"
                sort_str = f"{idate}:bulk_tf:{u.legacy_row_id:09d}"
                jobs.append(
                    _MovementJob(
                        date=idate,
                        priority=2,
                        sort_key=sort_str,
                        mtype=MovementsType.ISSUE,
                        map_entity_type="mov_iss",
                        map_key=key_str,
                        storage_src_id=u.warehouse_storage_id,
                        storage_dst_id=u.target_storage_id,
                        recipient_id=rec_id,
                        comment=_build_issue_comment(
                            "Перенесено зі старого складу (активне обладнання на техплощадці).",
                            row_remark=u.remark,
                            tovar_remark=u.tovar_remark,
                        ),
                        unit_specs=[u],
                    )
                )
            else:
                iss_groups.setdefault(
                    (
                        idate,
                        u.warehouse_storage_id,
                        u.target_storage_id,
                        rec_id,
                    ),
                    [],
                ).append(u)

        for (idate, src_wh_id, dst_tf_id, rec_id), group_units in iss_groups.items():
            key_str = f"{idate}:{src_wh_id}:{dst_tf_id}:{rec_id}:{min(u.legacy_row_id for u in group_units)}"
            jobs.append(
                _MovementJob(
                    date=idate,
                    priority=2,
                    sort_key=key_str,
                    mtype=MovementsType.ISSUE,
                    map_entity_type="mov_iss",
                    map_key=key_str,
                    storage_src_id=src_wh_id,
                    storage_dst_id=dst_tf_id,
                    recipient_id=rec_id,
                    comment="Перенесено зі старого складу (активне обладнання на техплощадці).",
                    unit_specs=group_units,
                )
            )

        # 3) CLIENT_ISSUE (Контур В: клієнти — серійні групуються за шапкою, несерійні створюються 1-до-1 на рядок)
        ci_groups: Dict[Tuple[str, int, int, str, str, int], List[_UnitSpec]] = {}
        for u in unit_specs:
            if u.contour != "C":
                continue
            odate = u.issue_date or u.tovar_date
            rec_id = u.recipient_worker_id or fallback_worker_id
            if u.is_bulk_issue:
                key_str = f"bulk_out:{u.legacy_row_id}"
                sort_str = f"{odate}:bulk_out:{u.legacy_row_id:09d}"
                jobs.append(
                    _MovementJob(
                        date=odate,
                        priority=3,
                        sort_key=sort_str,
                        mtype=MovementsType.CLIENT_ISSUE,
                        map_entity_type="mov_ci",
                        map_key=key_str,
                        storage_src_id=u.warehouse_storage_id,
                        storage_dst_id=u.target_storage_id,
                        recipient_id=rec_id,
                        contract_number=u.contract_number,
                        installation_address=u.installation_address,
                        comment=_build_issue_comment(
                            "Перенесено зі старого складу (обладнання у клієнта).",
                            row_remark=u.remark,
                            tovar_remark=u.tovar_remark,
                            project_number=u.project_number,
                        ),
                        unit_specs=[u],
                    )
                )
            else:
                ci_groups.setdefault(
                    (
                        odate,
                        u.warehouse_storage_id,
                        u.target_storage_id,
                        u.contract_number,
                        u.installation_address,
                        rec_id,
                    ),
                    [],
                ).append(u)

        for (odate, src_wh_id, dst_cl_id, contract, addr, rec_id), group_units in ci_groups.items():
            key_str = f"{odate}:{src_wh_id}:{dst_cl_id}:{rec_id}:{min(u.legacy_row_id for u in group_units)}"
            jobs.append(
                _MovementJob(
                    date=odate,
                    priority=3,
                    sort_key=key_str,
                    mtype=MovementsType.CLIENT_ISSUE,
                    map_entity_type="mov_ci",
                    map_key=key_str,
                    storage_src_id=src_wh_id,
                    storage_dst_id=dst_cl_id,
                    recipient_id=rec_id,
                    contract_number=contract,
                    installation_address=addr,
                    comment="Перенесено зі старого складу (обладнання у клієнта).",
                    unit_specs=group_units,
                )
            )

        # 4) Дельта-рухи (RETURN, MOVEMENT, ISSUE, CLIENT_ISSUE, WRITE_OFF для вже існуючих Product)
        jobs.extend(delta_job_buckets.values())

        # Хронологічне сортування (найстаріші рухи отримують менший id; усередині дати: ADMISSION -> RETURN/MOVEMENT -> ISSUE -> CLIENT_ISSUE -> WRITE_OFF)
        jobs.sort(key=lambda j: (j.date, j.priority, j.sort_key))

        # Створення рухів пакетами (усуває O(N^2) сканування identity_map SQLAlchemy при поштучному flush)
        pending_flush_records: List[Tuple[_MovementJob, Any, Any]] = []

        def _flush_movement_batch() -> None:
            if not pending_flush_records:
                return
            self.session.flush()
            for b_job, target_entity, act_obj in pending_flush_records:
                rec_id = int(target_entity.id)
                self._queue_audit(act_obj, rec_id)
                self._record_map(b_job.map_entity_type, b_job.map_key[:191], rec_id)
                self._record_map("mov_id", str(rec_id), rec_id)
            pending_flush_records.clear()

        for job in jobs:
            pos_list: List[MovementProductsCatalog] = []
            pos_audit_lines: List[LineChange] = []
            unit_audit_lines: List[LineChange] = []
            total_cost = 0.0

            if job.mtype == MovementsType.ADMISSION:
                serial_buckets: Dict[Tuple[int, float], List[Product]] = {}
                bulk_lots: List[Tuple[_UnitSpec, Product]] = []
                all_adm_units: List[Tuple[_UnitSpec, Product]] = []
                for u in job.unit_specs:
                    prods = products_by_unit_key[(u.map_entity_type, u.legacy_row_id)]
                    for p in prods:
                        all_adm_units.append((u, p))
                    if len(prods) == 1 and (u.catalog_divisible or (u.is_bulk_issue and u.qty != 1.0)):
                        bulk_lots.append((u, prods[0]))
                    else:
                        serial_buckets.setdefault((u.catalog_id, u.unit_price_uah), []).extend(prods)

                for (cid, unit_price), prods in serial_buckets.items():
                    mpc = MovementProductsCatalog(
                        id_product_catalog=cid,
                        count=len(prods),
                        price=unit_price,
                        products=prods,
                    )
                    pos_list.append(mpc)
                    total_cost += len(prods) * unit_price
                    pos_audit_lines.append(
                        LineChange(
                            kind="added",
                            title=self.catalog_titles.get(cid, str(cid)),
                            new=f"{len(prods)} × {unit_price}",
                        )
                    )
                for u, p in bulk_lots:
                    lot_price = round(u.qty * u.unit_price_uah, 2)
                    mpc = MovementProductsCatalog(
                        id_product_catalog=u.catalog_id,
                        count=1,
                        price=lot_price,
                        products=[p],
                    )
                    pos_list.append(mpc)
                    total_cost += lot_price
                    pos_audit_lines.append(
                        LineChange(
                            kind="added",
                            title=self.catalog_titles.get(u.catalog_id, str(u.catalog_id)),
                            new=f"1 × {lot_price}",
                        )
                    )

                if len(all_adm_units) <= 50:
                    for u, p in all_adm_units:
                        unit_audit_lines.append(
                            LineChange(
                                kind="added",
                                title=f"Одиниця №{p.id} — {u.catalog_title}",
                                new=_format_unit_label(p.serial_number or "", p.count),
                            )
                        )
                else:
                    unit_audit_lines.append(
                        LineChange(kind="added", title="Одиниці ТМЦ", new=f"{len(all_adm_units)} шт.")
                    )
            else:
                by_cat_prods: Dict[int, List[Product]] = {}
                for u in job.unit_specs:
                    by_cat_prods.setdefault(u.catalog_id, []).extend(
                        products_by_unit_key[(u.map_entity_type, u.legacy_row_id)]
                    )
                for item in job.delta_items:
                    by_cat_prods.setdefault(item.catalog_id, []).append(item.product)
                for cid, prods in by_cat_prods.items():
                    pos_list.append(
                        MovementProductsCatalog(
                            id_product_catalog=cid,
                            count=len(prods),
                            price=0.0,
                            products=prods,
                        )
                    )
                    pos_audit_lines.append(
                        LineChange(
                            kind="added",
                            title=self.catalog_titles.get(cid, str(cid)),
                            new=f"{len(prods)} × 0.0",
                        )
                    )

            total_cost = round(total_cost, 2)
            movement = Movement(
                type=job.mtype,
                id_user=self.actor_login,
                id_incoming_storage=job.storage_src_id,
                id_destination_storage=job.storage_dst_id,
                id_incoming_owner=owner_id if job.storage_src_id is not None else None,
                id_destination_owner=owner_id if job.storage_dst_id is not None else None,
                date=job.date,
                comment=job.comment,
                status=MovementsStatus.CLOSED,
                total_cost=total_cost,
                products_catalog=pos_list,
            )

            def _apply_product_updates() -> None:
                for u in job.unit_specs:
                    for p in products_by_unit_key[(u.map_entity_type, u.legacy_row_id)]:
                        if job.storage_dst_id is not None:
                            p.id_storage = job.storage_dst_id
                        self.session.add(p)
                for item in job.delta_items:
                    if item.update_storage and job.storage_dst_id is not None:
                        item.product.id_storage = job.storage_dst_id
                    if item.mark_deleted:
                        item.product.is_deleted = True
                    self.session.add(item.product)

            if job.mtype == MovementsType.ADMISSION:
                child = Admission(
                    id_payment_type=job.payment_type_id,
                    id_supplier=job.supplier_id,
                    flag_nds=False,
                    id_nds_rate=None,
                    dollar_rate=job.dollar_rate,
                    invoice_number=None,
                    movement=movement,
                )
                self.session.add(child)
                self.report.admissions_created += 1

                act = AdmissionCreated(
                    summary=AUDIT_SUMMARY_AUTO_MIGRATION,
                    lines=pos_audit_lines + unit_audit_lines,
                )
                act.fields["id_destination_storage"] = FieldChange(
                    new=self.storage_titles.get(job.storage_dst_id, str(job.storage_dst_id))
                )
                act.fields["id_destination_owner"] = FieldChange(
                    new=self.owner_titles.get(owner_id, str(owner_id))
                )
                act.fields["date"] = FieldChange(new=job.date)
                act.fields["status"] = FieldChange(new=movements_status_list[MovementsStatus.CLOSED])
                act.fields["total_cost"] = FieldChange(new=str(total_cost))
                act.fields["id_supplier"] = FieldChange(
                    new=self.supplier_titles.get(job.supplier_id, str(job.supplier_id))
                )
                act.fields["id_payment_type"] = FieldChange(
                    new=self.payment_type_titles.get(job.payment_type_id, str(job.payment_type_id))
                )
                if job.dollar_rate:
                    act.fields["dollar_rate"] = FieldChange(new=str(job.dollar_rate))
                pending_flush_records.append((job, child, act))

            elif job.mtype == MovementsType.ISSUE:
                child = Issue(
                    id_recipient=job.recipient_id,
                    movement=movement,
                )
                self.session.add(child)
                self.report.issues_created += 1
                _apply_product_updates()

                act = IssueCreated(
                    summary=AUDIT_SUMMARY_AUTO_MIGRATION,
                    lines=pos_audit_lines,
                )
                act.fields["id_incoming_storage"] = FieldChange(
                    new=self.storage_titles.get(job.storage_src_id, str(job.storage_src_id))
                )
                act.fields["id_destination_storage"] = FieldChange(
                    new=self.storage_titles.get(job.storage_dst_id, str(job.storage_dst_id))
                )
                act.fields["id_recipient"] = FieldChange(
                    new=self.worker_fios.get(job.recipient_id, str(job.recipient_id))
                )
                act.fields["date"] = FieldChange(new=job.date)
                act.fields["status"] = FieldChange(new=movements_status_list[MovementsStatus.CLOSED])
                if job.comment:
                    act.fields["comment"] = FieldChange(new=job.comment)
                pending_flush_records.append((job, child, act))

            elif job.mtype == MovementsType.CLIENT_ISSUE:
                child = ClientIssue(
                    id_recipient=job.recipient_id,
                    contract_number=job.contract_number,
                    installation_address=job.installation_address,
                    movement=movement,
                )
                self.session.add(child)
                self.report.client_issues_created += 1
                _apply_product_updates()

                act = ClientIssueCreated(
                    summary=AUDIT_SUMMARY_AUTO_MIGRATION,
                    lines=pos_audit_lines,
                )
                act.fields["id_incoming_storage"] = FieldChange(
                    new=self.storage_titles.get(job.storage_src_id, str(job.storage_src_id))
                )
                act.fields["id_destination_storage"] = FieldChange(
                    new=self.storage_titles.get(job.storage_dst_id, str(job.storage_dst_id))
                )
                act.fields["id_recipient"] = FieldChange(
                    new=self.worker_fios.get(job.recipient_id, str(job.recipient_id))
                )
                act.fields["contract_number"] = FieldChange(new=job.contract_number or MISSING_LABEL)
                act.fields["installation_address"] = FieldChange(
                    new=job.installation_address or MISSING_LABEL
                )
                act.fields["date"] = FieldChange(new=job.date)
                act.fields["status"] = FieldChange(new=movements_status_list[MovementsStatus.CLOSED])
                if job.comment:
                    act.fields["comment"] = FieldChange(new=job.comment)
                pending_flush_records.append((job, child, act))

            else:
                # RETURN / MOVEMENT / WRITE_OFF: базовий Movement без окремої дочірньої таблиці
                self.session.add(movement)
                _apply_product_updates()

                if job.mtype == MovementsType.RETURN:
                    act = ReturnCreated(summary=AUDIT_SUMMARY_AUTO_MIGRATION, lines=pos_audit_lines)
                elif job.mtype == MovementsType.MOVEMENT:
                    act = TransferCreated(summary=AUDIT_SUMMARY_AUTO_MIGRATION, lines=pos_audit_lines)
                else:
                    act = WriteOffCreated(summary=AUDIT_SUMMARY_AUTO_MIGRATION, lines=pos_audit_lines)

                if job.storage_src_id is not None:
                    act.fields["id_incoming_storage"] = FieldChange(
                        new=self.storage_titles.get(job.storage_src_id, str(job.storage_src_id))
                    )
                if job.storage_dst_id is not None:
                    act.fields["id_destination_storage"] = FieldChange(
                        new=self.storage_titles.get(job.storage_dst_id, str(job.storage_dst_id))
                    )
                act.fields["date"] = FieldChange(new=job.date)
                act.fields["comment"] = FieldChange(new=job.comment)
                act.fields["status"] = FieldChange(new=movements_status_list[MovementsStatus.CLOSED])
                pending_flush_records.append((job, movement, act))

            if len(pending_flush_records) >= MOVEMENT_FLUSH_BATCH_SIZE:
                _flush_movement_batch()

        _flush_movement_batch()

        if self.pending_maps:
            self.session.add_all(self.pending_maps)
        if self.pending_audits:
            self.session.add_all(self.pending_audits)
            self.report.audit_logs_created = len(self.pending_audits)
        self.report.usd_rate_fallbacks = list(self.rates.fallback_warnings)
        self.session.flush()
        return self.report


def run_migration(
    target_engine: Engine,
    snapshot: LegacySnapshot,
    *,
    rates: Optional[NbuRatesProvider] = None,
    owner_title: str = "Старий склад",
    payment_type_title: str = "Міграція (старий склад)",
    actor_login: str = "admin",
    target_warehouse_id: Optional[int] = None,
    dry_run: bool = False,
) -> MigrationReport:
    """Виконує перенесення в одній транзакції. При `dry_run=True` транзакція відкочується."""
    rates_provider = rates or NbuRatesProvider(allow_network=True)
    with target_engine.connect() as conn:
        trans = conn.begin()
        try:
            with Session(bind=conn) as session:
                migrator = _LegacyMigrator(
                    session,
                    snapshot,
                    rates_provider,
                    owner_title=owner_title,
                    payment_type_title=payment_type_title,
                    actor_login=actor_login,
                    target_warehouse_id=target_warehouse_id,
                    dry_run=dry_run,
                )
                report = migrator.run()
            if dry_run:
                trans.rollback()
            else:
                trans.commit()
            return report
        except Exception:
            trans.rollback()
            raise
