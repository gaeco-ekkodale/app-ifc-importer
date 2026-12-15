# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""The use cases the app is assigned to: the state topics the broker shows it.

Only use cases that are assigned are offered or written; the event router would
refuse the changes of any other.
"""
import sys
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from confluent_kafka import KafkaException

from src.access_rights import READ, WRITE, AccessRights, Caller, calling_user
from src.assigned_use_cases import AssignedUseCases, assigned_use_cases
from src.features.identity.crud import create_import_source, get_import_source
from src.features.project.crud import get_project_by_code, replace_projects
from src.features.project.schemas import ProjectCreate
from src.routes import imports, project
from src.usecase_consumer import UseCases
from tests.conftest import KAFKA

ASSIGNED = "11111111-1111-1111-1111-111111111111"
UNASSIGNED = "22222222-2222-2222-2222-222222222222"
NOT_READABLE = "33333333-3333-3333-3333-333333333333"
BUILDING = "0f3c5a41-9d2e-4c7b-8a16-b5e2d8c41f90"


def state_topic(use_case_id: str) -> str:
    return f"ekkodale.gaeco.graph.public.{use_case_id}.current"


class FakeAdmin:
    """An admin client whose metadata names the given topics."""

    def __init__(self, topics, error=None):
        self.topics = topics
        self.error = error
        self.created = 0

    def __call__(self, config):
        self.created += 1
        return self

    def list_topics(self, timeout):
        if self.error:
            raise self.error
        return SimpleNamespace(topics={topic: object() for topic in self.topics})


class TestAssignedUseCases:

    async def test_are_the_state_topics_the_broker_shows(self):
        admin = FakeAdmin([
            state_topic(ASSIGNED),
            state_topic(ASSIGNED.upper()),
            "ekkodale.gaeco.graph.public.not-a-use-case.current",
            "ekkodale.gaeco.graph.public.inbox",
            "ekkodale.gaeco.core-use-case.public.usecases",
        ])

        assert await AssignedUseCases(KAFKA, admin_factory=admin).ids() == {ASSIGNED}

    async def test_asks_the_broker_again_only_after_a_few_seconds(self):
        now = [0.0]
        admin = FakeAdmin([])
        assignments = AssignedUseCases(KAFKA, admin_factory=admin, clock=lambda: now[0])

        await assignments.ids()
        now[0] = AssignedUseCases.CACHE_S - 1
        await assignments.ids()
        assert admin.created == 1

        now[0] = AssignedUseCases.CACHE_S + 1
        await assignments.ids()
        assert admin.created == 2

    async def test_refuses_a_use_case_that_is_not_assigned(self):
        assignments = AssignedUseCases(KAFKA, admin_factory=FakeAdmin([state_topic(ASSIGNED)]))

        await assignments.require(ASSIGNED.upper())
        with pytest.raises(HTTPException) as refused:
            await assignments.require(UNASSIGNED)

        assert refused.value.status_code == 403
        assert refused.value.detail.startswith(f"App app-ifc-importer is not assigned to use case {UNASSIGNED}.")

    async def test_an_unreachable_broker_is_no_answer(self):
        assignments = AssignedUseCases(KAFKA, admin_factory=FakeAdmin([], error=KafkaException("down")))

        with pytest.raises(HTTPException) as failed:
            await assignments.ids()

        assert failed.value.status_code == 503


def caller_with(*rights) -> Caller:
    """A user whose one group has the given ``(use case, right)`` pairs."""
    access = AccessRights()
    access.put_group("group-1", "/team")
    for use_case_id, right in rights:
        access.put_right(use_case_id, "group-1", right)
    access.user_groups.mark_caught_up()
    access.file_rights.mark_caught_up()
    return Caller(access, ["/team"])


def api_for(router, caller: Caller, *assigned_ids) -> FastAPI:
    """The router with the user and the assigned use cases faked."""
    service = AssignedUseCases(KAFKA, admin_factory=FakeAdmin([state_topic(i) for i in assigned_ids]))
    api = FastAPI()
    api.include_router(router)
    api.dependency_overrides[calling_user] = lambda: caller
    api.dependency_overrides[assigned_use_cases] = lambda: service
    return api


async def send(api: FastAPI, method: str, url: str):
    async with AsyncClient(transport=ASGITransport(app=api), base_url="http://test") as client:
        return await client.request(method, url)


async def test_offers_the_use_cases_that_are_assigned_and_readable(monkeypatch):
    use_cases = UseCases()
    for use_case_id, name in ((ASSIGNED, "Assigned"), (UNASSIGNED, "Unassigned"), (NOT_READABLE, "Hidden")):
        use_cases.put(use_case_id, name)
    monkeypatch.setitem(sys.modules, "app", SimpleNamespace(use_cases=use_cases))
    caller = caller_with((ASSIGNED, READ), (UNASSIGNED, WRITE))

    response = await send(api_for(project.router, caller, ASSIGNED, NOT_READABLE), "GET", "/use-cases")

    assert response.status_code == 200
    assert response.json() == [{"id": ASSIGNED, "name": "Assigned"}]


async def keep_buildings(sessions, *use_case_ids):
    """One building with the same code in each use case, as the state reader keeps it."""
    async with sessions() as session:
        for use_case_id in use_case_ids:
            await replace_projects(session, use_case_id, [ProjectCreate(
                use_case_id=use_case_id, project_code="B-1", building_name="Main",
                building_classification="Building", building_node_id=BUILDING,
            )])
        await session.commit()


async def test_lists_no_kept_building_of_a_use_case_no_longer_assigned(monkeypatch, sessions):
    await keep_buildings(sessions, ASSIGNED, UNASSIGNED)
    use_cases = UseCases()
    for use_case_id in (ASSIGNED, UNASSIGNED):
        use_cases.put(use_case_id, use_case_id)
    monkeypatch.setitem(sys.modules, "app", SimpleNamespace(use_cases=use_cases))

    async def database():
        async with sessions() as session:
            yield session

    api = api_for(project.router, caller_with((ASSIGNED, READ), (UNASSIGNED, READ)), ASSIGNED)
    api.dependency_overrides[project.database.get_db] = database
    response = await send(api, "GET", "/projects")

    assert response.status_code == 200
    assert [row["use_case_id"] for row in response.json()] == [ASSIGNED]


async def test_a_kept_building_of_a_use_case_no_longer_assigned_does_not_make_a_code_ambiguous(sessions):
    await keep_buildings(sessions, ASSIGNED, UNASSIGNED)

    async with sessions() as session:
        found = await get_project_by_code(session, "B-1", {ASSIGNED})

    assert found.use_case_id == ASSIGNED


async def test_removing_an_upload_of_an_unassigned_use_case_withdraws_nothing(monkeypatch, sessions):
    async with sessions() as session:
        source = await create_import_source(session, UNASSIGNED, "model.ifc", BUILDING)

    withdrawn = []

    async def withdraw_all(*args):
        withdrawn.append(args)
        return 0

    monkeypatch.setitem(sys.modules, "app", SimpleNamespace(
        delivery=SimpleNamespace(withdraw_all=withdraw_all), ifc_archive=None,
    ))

    async def database():
        async with sessions() as session:
            yield session

    api = api_for(imports.router, caller_with((UNASSIGNED, WRITE)), ASSIGNED)
    api.dependency_overrides[imports.database.get_db] = database
    response = await send(api, "DELETE", f"/imports/{source.id}")

    assert response.status_code == 403
    assert "not assigned" in response.json()["detail"]
    assert withdrawn == []
    async with sessions() as session:
        assert await get_import_source(session, source.id) is not None
