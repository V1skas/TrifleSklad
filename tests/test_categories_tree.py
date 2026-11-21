import pytest
from sqlalchemy import Text
from sqlmodel import SQLModel

from TrifleSklad import models
from TrifleSklad.dao.product_catalog import ProductCatalogDao
from TrifleSklad.dao.product_category import ProductCategoryDao
from TrifleSklad.dao_legacy import ProductCategoryDAO, ProductDAO
from TrifleSklad.services.errors import ServiceError
from TrifleSklad.services.product_category import ProductCategoryService
from tests.conftest import make_unit


def test_arbitrary_depth_tree_ordering_and_labels(session, rx_session):
    svc = ProductCategoryService()
    root = svc.add_one(models.ProductCategory(title="Мережеве"), "admin")
    lvl1 = svc.add_one(models.ProductCategory(title="Комутатори", id_parent=root.id), "admin")
    lvl2 = svc.add_one(models.ProductCategory(title="Керовані", id_parent=lvl1.id), "admin")
    lvl3 = svc.add_one(models.ProductCategory(title="L3", id_parent=lvl2.id), "admin")

    tree = ProductCategoryDao.get_all_ordered_for_tree_with_depth(session)
    assert [(c.title, depth) for c, depth in tree] == [
        ("Мережеве", 0),
        ("Комутатори", 1),
        ("Керовані", 2),
        ("L3", 3),
    ]

    options = ProductCategoryDao.get_hierarchy_options(session)
    assert [label for _id, label in options] == [
        "Мережеве",
        "— Комутатори",
        "— — Керовані",
        "— — — L3",
    ]

    path = ProductCategoryDao.get_ancestor_path(lvl3.id, session)
    assert [c.title for c in path] == ["Мережеве", "Комутатори", "Керовані"]


def test_recursive_category_filtering_and_cascade_options(session, rx_session, places):
    warehouse, _w2, _site, owner, _o2 = places
    svc = ProductCategoryService()
    root = svc.add_one(models.ProductCategory(title="Кабель"), "admin")
    lvl1 = svc.add_one(models.ProductCategory(title="Оптичний", id_parent=root.id), "admin")
    lvl2 = svc.add_one(models.ProductCategory(title="Підвісний", id_parent=lvl1.id), "admin")
    other = svc.add_one(models.ProductCategory(title="Інструмент"), "admin")

    p_deep = models.ProductCatalog(title="ОКП-12", unit="м", id_category=lvl2.id)
    p_other = models.ProductCatalog(title="Крімпер", unit="шт", id_category=other.id)
    session.add_all([p_deep, p_other])
    session.commit()

    # ProductCatalogDao знаходить товар із 3-го рівня за фільтром кореня й проміжної категорії
    assert ProductCatalogDao.get_count_with_search(session, category_id=str(root.id)) == 1
    _, items_root = ProductCatalogDao.get_page(session, count_items=1, category_id=str(root.id))
    assert [i.id for i in items_root] == [p_deep.id]

    assert ProductCatalogDao.get_count_with_search(session, category_id=str(lvl1.id)) == 1
    assert set(ProductCategoryDAO.get_self_and_children_ids(root.id)) == {
        root.id,
        lvl1.id,
        lvl2.id,
    }

    # Каскадний вибір категорій за наявними одиницями піднімає всіх предків до кореня
    make_unit(session, p_deep, warehouse, owner, count=1)
    cascade = ProductDAO.get_categories_by_owner_storage(owner.id, warehouse.id)
    assert cascade == [
        (root.id, "Кабель"),
        (lvl1.id, "— Оптичний"),
        (lvl2.id, "— — Підвісний"),
    ]


def test_move_subtree_and_cycle_prevention(session, rx_session):
    svc = ProductCategoryService()
    a = svc.add_one(models.ProductCategory(title="A"), "admin")
    b = svc.add_one(models.ProductCategory(title="B", id_parent=a.id), "admin")
    c = svc.add_one(models.ProductCategory(title="C", id_parent=b.id), "admin")
    d = svc.add_one(models.ProductCategory(title="D"), "admin")

    # Перенос гілки B (яка має дитину C) під D тепер дозволений
    b.id_parent = d.id
    svc.edit_one(b, "admin")
    assert [node.title for node in ProductCategoryDao.get_ancestor_path(c.id, session)] == ["D", "B"]

    # Опції батька для D не повинні містити саму D та її нащадків (B, C)
    parent_ids = {int(cid) for cid, _label in svc.get_parent_options(exclude_id=d.id)}
    assert parent_ids == {a.id}

    # Спроба зробити D дочірньою для власного онука C блокується
    d.id_parent = c.id
    with pytest.raises(ServiceError, match="дочірню"):
        svc.edit_one(d, "admin")

    # Спроба зробити категорію батьком самої себе блокується
    a.id_parent = a.id
    with pytest.raises(ServiceError, match="самої себе"):
        svc.edit_one(a, "admin")


def test_duplicate_category_titles_allowed_only_for_non_siblings(session, rx_session):
    svc = ProductCategoryService()
    net = svc.add_one(models.ProductCategory(title="Мережа"), "admin")
    power = svc.add_one(models.ProductCategory(title="Живлення"), "admin")

    # Однакові назви в різних гілках — дозволені
    c1 = svc.add_one(models.ProductCategory(title="Аксесуари", id_parent=net.id), "admin")
    c2 = svc.add_one(models.ProductCategory(title="Аксесуари", id_parent=power.id), "admin")
    # Та сама назва на кореневому рівні (не сусід для c1/c2) — також дозволена
    c_root = svc.add_one(models.ProductCategory(title="Аксесуари"), "admin")
    assert len({c1.id, c2.id, c_root.id}) == 3

    # Дубль серед сусідів на кореневому рівні — заборонений
    with pytest.raises(ServiceError, match="вже існує"):
        svc.add_one(models.ProductCategory(title="Аксесуари"), "admin")

    # Дубль серед сусідів в одній батьківській категорії — заборонений
    with pytest.raises(ServiceError, match="вже існує"):
        svc.add_one(models.ProductCategory(title="Аксесуари", id_parent=net.id), "admin")

    # Перенос c2 у гілку net, де вже є сусід «Аксесуари», — заборонений
    c2.id_parent = net.id
    with pytest.raises(ServiceError, match="вже існує"):
        svc.edit_one(c2, "admin")


def test_user_text_columns_are_text_and_store_long_strings(session):
    expected_text_columns = {
        "roles": ["title", "description"],
        "actions": ["title", "description"],
        "workers": ["fio", "phone_number", "email", "position"],
        "product_categories": ["title", "description"],
        "products_catalog": ["title", "description", "unit"],
        "owners": ["title", "description"],
        "suppliers": [
            "title",
            "description",
            "address",
            "email",
            "contact_person",
            "contact_phone",
            "edrpou",
        ],
        "storages": ["title", "description", "address"],
        "products": ["serial_number"],
        "movements": ["comment"],
        "payment_types": ["description"],
        "nds_rates": ["description"],
        "admissions": ["invoice_number"],
        "client_issues": ["contract_number", "installation_address"],
        "sales": ["client_info"],
        "requests": ["comment"],
    }

    for table_name, cols in expected_text_columns.items():
        table = SQLModel.metadata.tables[table_name]
        for col_name in cols:
            assert isinstance(
                table.c[col_name].type, Text
            ), f"{table_name}.{col_name} має бути Text, а не {table.c[col_name].type!r}"

    long_str = "A" * 1000
    supplier = models.Supplier(
        title=long_str,
        description=long_str,
        address=long_str,
        email="test@example.com",
        contact_person=long_str,
        contact_phone=long_str,
        edrpou="12345678",
    )
    session.add(supplier)
    session.commit()
    session.refresh(supplier)
    assert len(supplier.address) == 1000
