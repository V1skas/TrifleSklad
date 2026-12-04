"""Тести для поля номера накладної (invoice_number) у постачаннях:
1. Поле є необов'язковим — кілька постачань можуть мати None / порожній рядок / пробіли.
2. Порожні/пробільні значення нормалізуються в None.
3. При заповненні перевіряється унікальність у БД (і на рівні DAO, і в is_invoice_number_exists),
   включно з пробілами на краях.
"""

from datetime import datetime

from sqlmodel import select

from TrifleSklad import models
from TrifleSklad.dao_legacy import AdmissionDAO
from TrifleSklad.declared import MovementsStatus, MovementsType


def _make_admission(session, places, invoice_number=None) -> models.Admission:
    warehouse, _, _, owner, _ = places
    supplier = session.exec(select(models.Supplier)).first()
    if supplier is None:
        supplier = models.Supplier(title="Постачальник")
        session.add(supplier)
        session.flush()
    pt = session.exec(select(models.PaymentType)).first()
    if pt is None:
        pt = models.PaymentType(title="Готівка")
        session.add(pt)
        session.flush()
    session.commit()

    return models.Admission(
        id_payment_type=pt.id,
        id_supplier=supplier.id,
        flag_nds=False,
        dollar_rate=0.0,
        invoice_number=invoice_number,
        movement=models.Movement(
            id_user="admin",
            id_destination_storage=warehouse.id,
            id_destination_owner=owner.id,
            date=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            comment="",
            status=MovementsStatus.IN_PROGRESS,
            type=MovementsType.ADMISSION,
            total_cost=0.0,
            products_catalog=[],
        ),
    )


def test_invoice_number_optional_and_normalized(rx_session, session, places):
    adm1 = _make_admission(session, places, invoice_number=None)
    ok1, _, id1 = AdmissionDAO.add_one(adm1, "admin")
    assert ok1

    adm2 = _make_admission(session, places, invoice_number="")
    ok2, _, id2 = AdmissionDAO.add_one(adm2, "admin")
    assert ok2

    adm3 = _make_admission(session, places, invoice_number="   ")
    ok3, _, id3 = AdmissionDAO.add_one(adm3, "admin")
    assert ok3

    for adm_id in (id1, id2, id3):
        saved = session.get(models.Admission, adm_id)
        assert saved is not None
        assert saved.invoice_number is None

    assert AdmissionDAO.is_invoice_number_exists(None) is False
    assert AdmissionDAO.is_invoice_number_exists("") is False
    assert AdmissionDAO.is_invoice_number_exists("   ") is False


def test_invoice_number_uniqueness_on_create(rx_session, session, places):
    adm1 = _make_admission(session, places, invoice_number="  INV-100  ")
    ok1, _, id1 = AdmissionDAO.add_one(adm1, "admin")
    assert ok1
    saved1 = session.get(models.Admission, id1)
    assert saved1.invoice_number == "INV-100"

    assert AdmissionDAO.is_invoice_number_exists("INV-100") is True
    assert AdmissionDAO.is_invoice_number_exists(" INV-100 ") is True
    assert AdmissionDAO.is_invoice_number_exists("INV-100", exclude_id=id1) is False

    # Дублікат (точний і з пробілами) відхиляється на рівні DAO
    dup_exact = _make_admission(session, places, invoice_number="INV-100")
    ok_dup1, msg1, _ = AdmissionDAO.add_one(dup_exact, "admin")
    assert ok_dup1 is False
    assert "вже існує" in msg1

    dup_spaces = _make_admission(session, places, invoice_number="  INV-100 ")
    ok_dup2, msg2, _ = AdmissionDAO.add_one(dup_spaces, "admin")
    assert ok_dup2 is False
    assert "вже існує" in msg2


def test_invoice_number_uniqueness_with_legacy_untrimmed_db_row(rx_session, session, places):
    warehouse, _, _, owner, _ = places
    supplier = models.Supplier(title="Постачальник Legacy")
    pt = models.PaymentType(title="Безготівковий")
    session.add_all([supplier, pt])
    session.flush()
    mov = models.Movement(
        id_user="admin",
        id_destination_storage=warehouse.id,
        id_destination_owner=owner.id,
        date="2026-01-01 00:00:00",
        status=MovementsStatus.IN_PROGRESS,
        type=MovementsType.ADMISSION,
        total_cost=0.0,
    )
    session.add(mov)
    session.flush()
    legacy = models.Admission(
        id=mov.id,
        id_payment_type=pt.id,
        id_supplier=supplier.id,
        invoice_number=" LEGACY-1 ",
    )
    session.add(legacy)
    session.commit()

    assert AdmissionDAO.is_invoice_number_exists("LEGACY-1") is True
    dup = _make_admission(session, places, invoice_number="LEGACY-1")
    ok, msg, _ = AdmissionDAO.add_one(dup, "admin")
    assert ok is False
    assert "вже існує" in msg


def test_invoice_number_uniqueness_on_edit(rx_session, session, places):
    adm1 = _make_admission(session, places, invoice_number="INV-1")
    ok1, _, id1 = AdmissionDAO.add_one(adm1, "admin")
    assert ok1

    adm2 = _make_admission(session, places, invoice_number="INV-2")
    ok2, _, id2 = AdmissionDAO.add_one(adm2, "admin")
    assert ok2

    # Редагування свого запису зі збереженням свого ж номера дозволене
    loaded2 = AdmissionDAO.get_by_id_with_supplier_movement_product_storage_owner(id2)
    loaded2.invoice_number = " INV-2 "
    ok_self, _, _ = AdmissionDAO.edit_one(loaded2, "admin")
    assert ok_self is True

    # Спроба поставити номер іншого постачання — відхиляється
    loaded2 = AdmissionDAO.get_by_id_with_supplier_movement_product_storage_owner(id2)
    loaded2.invoice_number = "INV-1"
    ok_conflict, msg, _ = AdmissionDAO.edit_one(loaded2, "admin")
    assert ok_conflict is False
    assert "вже існує" in msg

    # Очищення номера накладної дозволене і зберігається як None
    loaded2 = AdmissionDAO.get_by_id_with_supplier_movement_product_storage_owner(id2)
    loaded2.invoice_number = "   "
    ok_clear, _, _ = AdmissionDAO.edit_one(loaded2, "admin")
    assert ok_clear is True
    session.expire_all()
    assert session.get(models.Admission, id2).invoice_number is None
