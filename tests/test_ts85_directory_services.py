"""Unit-тести для TS-85: доперенесені методи довідникових DAO/Service."""

from sqlmodel import Session

from TrifleSklad import models
from TrifleSklad.declared import StorageType
from TrifleSklad.services.nds_rate import NdsRateService
from TrifleSklad.services.owner import OwnerService
from TrifleSklad.services.payment_type import PaymentTypeService
from TrifleSklad.services.product_catalog import ProductCatalogService
from TrifleSklad.services.product_category import ProductCategoryService
from TrifleSklad.services.storage import StorageService
from TrifleSklad.services.worker import WorkerService


def test_default_id_services(session: Session, rx_session):
    w_def = models.Worker(fio="Працівник За Замовчуванням", is_default=True)
    w_other = models.Worker(fio="Інший Працівник", is_default=False)
    o_def = models.Owner(title="Власник За Замовчуванням", is_default=True)
    pt_def = models.PaymentType(title="Безготівковий", is_default=True)
    nds_def = models.NDSRate(title="ПДВ 20%", rate=20.0, is_default=True)
    st_wh = models.Storage(title="Склад осн.", type=StorageType.WAREHOUSE, is_default=True)
    st_site = models.Storage(title="Площадка осн.", type=StorageType.TECHNICAL_SITE, is_default=True)
    session.add_all([w_def, w_other, o_def, pt_def, nds_def, st_wh, st_site])
    session.commit()

    assert WorkerService().get_default_id() == w_def.id
    assert OwnerService().get_default_id() == o_def.id
    assert PaymentTypeService().get_default_id() == pt_def.id
    assert NdsRateService().get_default_id() == nds_def.id
    assert StorageService().get_default_id(StorageType.WAREHOUSE) == st_wh.id
    assert StorageService().get_default_id(StorageType.TECHNICAL_SITE) == st_site.id
    assert StorageService().get_default_id(StorageType.DEPARTMENT) is None


def test_storage_service_is_type_and_get_all_by_type(session: Session, rx_session):
    wh = models.Storage(title="Склад 1", type=StorageType.WAREHOUSE)
    site = models.Storage(title="Площадка 1", type=StorageType.TECHNICAL_SITE)
    deleted_wh = models.Storage(title="Видалений склад", type=StorageType.WAREHOUSE, is_deleted=True)
    session.add_all([wh, site, deleted_wh])
    session.commit()

    svc = StorageService()
    assert svc.is_type(wh.id, StorageType.WAREHOUSE) is True
    assert svc.is_type(wh.id, StorageType.CLIENT) is False
    assert svc.is_type(site.id, (StorageType.TECHNICAL_SITE, StorageType.DEPARTMENT)) is True
    assert svc.is_type(deleted_wh.id, StorageType.WAREHOUSE) is False
    assert svc.is_type(999999, StorageType.WAREHOUSE) is False

    warehouses = svc.get_all_by_type(StorageType.WAREHOUSE)
    assert [s.id for s in warehouses] == [wh.id]


def test_product_catalog_and_category_migrated_methods(session: Session, rx_session):
    cat_svc = ProductCategoryService()
    root = cat_svc.add_one(models.ProductCategory(title="Коренева"), "admin")
    child = cat_svc.add_one(models.ProductCategory(title="Дочірня", id_parent=root.id), "admin")
    assert set(cat_svc.get_self_and_descendant_ids(root.id)) == {root.id, child.id}

    p1 = models.ProductCatalog(title="Кабель UTP", unit="бух", id_category=child.id)
    p2 = models.ProductCatalog(title="Свіч 8p", unit="шт", id_category=root.id)
    p_del = models.ProductCatalog(title="Кабель UTP", unit="бух", id_category=child.id, is_deleted=True)
    session.add_all([p1, p2, p_del])
    session.commit()

    prod_svc = ProductCatalogService()
    found = prod_svc.get_by_title_and_unit("Кабель UTP", "бух")
    assert found is not None and found.id == p1.id
    assert prod_svc.get_by_title_and_unit("Кабель UTP", "шт") is None

    remaining = prod_svc.get_all_exclude_ids([p1.id])
    assert [p.id for p in remaining] == [p2.id]
