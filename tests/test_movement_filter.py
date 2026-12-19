"""TS-57: фільтр списків руху за позиціями каталогу, що входять до руху.

Перевіряє корельований EXISTS-предикат `movement_filter_conditions(catalog_ids=...)`
через обидва шляхи запиту: прямий по таблиці Movement (`MovementService.get_by_type_paginated`,
яким ідуть write_off/movements/returns) і через підзапит `movement_ids`
(`IssueService.get_paginated`, спільний шаблон для admission/issue/client_issue/sale/sale_returns).
Семантика — «містить будь-яку з обраних позицій» (OR)."""

from TrifleSklad import models
from TrifleSklad.services.client_issue import ClientIssueService
from TrifleSklad.services.issue import IssueService
from TrifleSklad.services.movement import MovementService
from TrifleSklad.declared import MovementsType, StorageType
from tests.conftest import make_movement, make_unit


def test_movement_dao_filters_by_contained_catalog(rx_session, session, catalog, places):
    cable, device = catalog
    warehouse, _, _, owner, _ = places
    cable_unit = make_unit(session, cable, warehouse, owner, count=100)
    device_unit = make_unit(session, device, warehouse, owner, serial="SN-1")
    m_cable = make_movement(
        session, MovementsType.WRITE_OFF, [cable_unit],
        incoming_storage=warehouse, incoming_owner=owner,
    )
    m_device = make_movement(
        session, MovementsType.WRITE_OFF, [device_unit],
        incoming_storage=warehouse, incoming_owner=owner,
    )

    _, only_cable = MovementService().get_by_type_paginated(
        MovementsType.WRITE_OFF, catalog_ids=[cable.id]
    )
    assert [m.id for m in only_cable] == [m_cable.id]

    _, only_device = MovementService().get_by_type_paginated(
        MovementsType.WRITE_OFF, catalog_ids=[device.id]
    )
    assert [m.id for m in only_device] == [m_device.id]

    _, both = MovementService().get_by_type_paginated(
        MovementsType.WRITE_OFF, catalog_ids=[cable.id, device.id]
    )
    assert {m.id for m in both} == {m_cable.id, m_device.id}

    # Порожній / без фільтра — повертає всі рухи типу.
    _, empty_filter = MovementService().get_by_type_paginated(
        MovementsType.WRITE_OFF, catalog_ids=[]
    )
    assert {m.id for m in empty_filter} == {m_cable.id, m_device.id}

    _, unfiltered = MovementService().get_by_type_paginated(MovementsType.WRITE_OFF)
    assert {m.id for m in unfiltered} == {m_cable.id, m_device.id}


def test_typed_dao_filters_by_contained_catalog_via_subquery(rx_session, session, catalog, places):
    cable, device = catalog
    warehouse, _, site, owner, _ = places
    cable_unit = make_unit(session, cable, warehouse, owner, count=100)
    device_unit = make_unit(session, device, warehouse, owner, serial="SN-2")
    m_cable = make_movement(
        session, MovementsType.ISSUE, [cable_unit],
        incoming_storage=warehouse, incoming_owner=owner, destination_storage=site,
    )
    m_device = make_movement(
        session, MovementsType.ISSUE, [device_unit],
        incoming_storage=warehouse, incoming_owner=owner, destination_storage=site,
    )
    session.add(models.Issue(id=m_cable.id, id_recipient=1))
    session.add(models.Issue(id=m_device.id, id_recipient=1))
    session.commit()

    _, only_device = IssueService().get_paginated(catalog_ids=[device.id])
    assert [i.id for i in only_device] == [m_device.id]

    _, unfiltered = IssueService().get_paginated()
    assert {i.id for i in unfiltered} == {m_cable.id, m_device.id}


def test_client_issue_dao_filters_by_destination_storage(rx_session, session, catalog, places):
    _, device = catalog
    warehouse, _, _, owner, _ = places
    client1 = models.Storage(title="Клієнт А", type=StorageType.CLIENT)
    client2 = models.Storage(title="Клієнт Б", type=StorageType.CLIENT)
    worker = models.Worker(fio="Відповідальний 1")
    session.add_all([client1, client2, worker])
    session.commit()

    u1 = make_unit(session, device, warehouse, owner, serial="SN-C1")
    u2 = make_unit(session, device, warehouse, owner, serial="SN-C2")
    m1 = make_movement(
        session, MovementsType.CLIENT_ISSUE, [u1],
        incoming_storage=warehouse, incoming_owner=owner, destination_storage=client1,
    )
    m2 = make_movement(
        session, MovementsType.CLIENT_ISSUE, [u2],
        incoming_storage=warehouse, incoming_owner=owner, destination_storage=client2,
    )
    session.add(models.ClientIssue(id=m1.id, id_recipient=worker.id, installation_address="Адреса 1"))
    session.add(models.ClientIssue(id=m2.id, id_recipient=worker.id, installation_address="Адреса 2"))
    session.commit()

    _, only_c1 = ClientIssueService().get_paginated(destination_storage=str(client1.id))
    assert [ci.id for ci in only_c1] == [m1.id]

    _, only_c2 = ClientIssueService().get_paginated(destination_storage=str(client2.id))
    assert [ci.id for ci in only_c2] == [m2.id]

    _, all_ci = ClientIssueService().get_paginated(destination_storage="all")
    assert {ci.id for ci in all_ci} == {m1.id, m2.id}
