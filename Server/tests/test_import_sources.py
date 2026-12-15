# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""Tests for treating an upload as a thing rather than as an action.

An upload having an identity of its own is what makes "replace this model" a
different request from "add another one", and the diff on replacement rests
entirely on that: without it there is nothing to compare a new version against.
"""
import pytest
from sqlalchemy.exc import IntegrityError

from src.features.identity import crud
from src.features.identity.crud import (
    ImportSourceNameTaken,
    create_import_source,
    delete_import_source,
    find_or_create_import_source,
    get_import_source,
    get_import_sources,
    rename_import_source,
)

USE_CASE = "uc-1"
BUILDING = "0f3c5a41-9d2e-4c7b-8a16-b5e2d8c41f90"
OTHER_BUILDING = "7b91e0c2-1d44-4a09-9f22-3c7ab0e5d118"


class TestFindOrCreate:
    """find_or_create_import_source()"""

    async def test_creates_one_on_first_publish(self, session):
        source = await find_or_create_import_source(session, USE_CASE, BUILDING, "model.ifc")

        assert source.id
        assert source.file_name == "model.ifc"
        assert source.building_node_id == BUILDING

    async def test_publishing_the_same_file_again_is_the_same_upload(self, session):
        """Which is what makes it a replacement rather than a second copy of the
        whole model in the graph."""
        first = await find_or_create_import_source(session, USE_CASE, BUILDING, "model.ifc")
        second = await find_or_create_import_source(session, USE_CASE, BUILDING, "model.ifc")

        assert first.id == second.id

    async def test_the_same_name_against_another_building_is_another_upload(self, session):
        """Two buildings can legitimately have a model called model.ifc, and they
        are not versions of each other."""
        first = await find_or_create_import_source(session, USE_CASE, BUILDING, "model.ifc")
        second = await find_or_create_import_source(session, USE_CASE, OTHER_BUILDING, "model.ifc")

        assert first.id != second.id

    async def test_another_name_is_another_upload(self, session):
        first = await find_or_create_import_source(session, USE_CASE, BUILDING, "architecture.ifc")
        second = await find_or_create_import_source(session, USE_CASE, BUILDING, "structure.ifc")

        assert first.id != second.id

    async def test_a_name_is_carried_by_one_upload_only(self, session):
        """The handle the upload flow finds an upload by. Two rows behind it
        would make a republish replace whichever the database returned first."""
        await create_import_source(session, USE_CASE, "model.ifc", BUILDING, "Architektur")

        with pytest.raises(IntegrityError):
            await create_import_source(session, USE_CASE, "model.ifc", BUILDING, "Architektur")

    async def test_losing_the_race_to_create_it_takes_the_winners_upload(
        self, session, monkeypatch
    ):
        """Two publishes of a new file can both miss the lookup. The second
        insert hits the constraint and ends up with the upload the first one
        created, as if it had arrived a moment later."""
        winner = await create_import_source(session, USE_CASE, "model.ifc", BUILDING)

        lookup = crud._find_import_source
        calls = []

        async def missed_the_first_time(*args, **kwargs):
            calls.append(args)
            return None if len(calls) == 1 else await lookup(*args, **kwargs)

        monkeypatch.setattr(crud, "_find_import_source", missed_the_first_time)

        loser = await find_or_create_import_source(session, USE_CASE, BUILDING, "model.ifc")

        assert loser.id == winner.id
        assert len(await get_import_sources(session, USE_CASE)) == 1


class TestTrades:
    """The discipline a model was uploaded under."""

    async def test_the_same_name_under_another_tab_is_another_model(self, session):
        """An architecture model and a structural model of one building are two
        models, and they are allowed to be called the same thing. Without the
        discipline in the key, publishing modell.ifc under Statik would silently
        replace the one under Architektur - and withdraw its nodes."""
        architecture = await find_or_create_import_source(
            session, USE_CASE, BUILDING, "modell.ifc", "Architektur"
        )
        structure = await find_or_create_import_source(
            session, USE_CASE, BUILDING, "modell.ifc", "Statik"
        )

        assert architecture.id != structure.id

    async def test_the_same_name_under_the_same_tab_is_a_replacement(self, session):
        first = await find_or_create_import_source(
            session, USE_CASE, BUILDING, "modell.ifc", "Architektur"
        )
        second = await find_or_create_import_source(
            session, USE_CASE, BUILDING, "modell.ifc", "Architektur"
        )

        assert first.id == second.id

    async def test_the_list_shows_only_the_open_tab(self, session):
        await find_or_create_import_source(session, USE_CASE, BUILDING, "a.ifc", "Architektur")
        await find_or_create_import_source(session, USE_CASE, BUILDING, "b.ifc", "Statik")

        listed = await get_import_sources(session, USE_CASE, BUILDING, "Statik")

        assert [source.file_name for source in listed] == ["b.ifc"]

    async def test_records_the_discipline(self, session):
        source = await find_or_create_import_source(
            session, USE_CASE, BUILDING, "a.ifc", "Haustechnik"
        )

        assert source.trade == "Haustechnik"


class TestRename:
    """rename_import_source()"""

    async def test_keeps_the_id_when_the_file_is_called_something_else(self, session):
        """The name is an attribute of the upload. Replacing a model with one
        that was exported under a new name is still a replacement."""
        created = await create_import_source(session, USE_CASE, "model.ifc", BUILDING)

        renamed = await rename_import_source(session, created.id, "model_v2.ifc")

        assert renamed.id == created.id
        assert renamed.file_name == "model_v2.ifc"

    async def test_reports_an_unknown_upload(self, session):
        assert await rename_import_source(session, "not-an-upload", "model.ifc") is None

    async def test_refuses_a_name_another_upload_has(self, session):
        """Taking it would leave two uploads behind one handle. The other one has
        to be removed or replaced instead."""
        taken = await create_import_source(session, USE_CASE, "taken.ifc", BUILDING, "Architektur")
        renamed = await create_import_source(session, USE_CASE, "model.ifc", BUILDING, "Architektur")

        with pytest.raises(ImportSourceNameTaken):
            await rename_import_source(session, renamed.id, "taken.ifc")

        assert (await get_import_source(session, renamed.id)).file_name == "model.ifc"
        assert (await get_import_source(session, taken.id)).file_name == "taken.ifc"

    async def test_losing_the_race_for_a_name_is_the_same_conflict(self, session, monkeypatch):
        """The check and the commit are not atomic; the constraint decides."""
        await create_import_source(session, USE_CASE, "taken.ifc", BUILDING)
        renamed = await create_import_source(session, USE_CASE, "model.ifc", BUILDING)

        async def not_taken_yet(*args, **kwargs):
            return None

        monkeypatch.setattr(crud, "_find_import_source", not_taken_yet)

        with pytest.raises(ImportSourceNameTaken):
            await rename_import_source(session, renamed.id, "taken.ifc")

    async def test_keeping_its_own_name_is_not_a_conflict(self, session):
        created = await create_import_source(session, USE_CASE, "model.ifc", BUILDING)

        renamed = await rename_import_source(session, created.id, "model.ifc")

        assert renamed.id == created.id

    async def test_the_name_may_be_taken_under_another_tab(self, session):
        """Only the same building and discipline is one handle."""
        await create_import_source(session, USE_CASE, "taken.ifc", BUILDING, "Statik")
        await create_import_source(session, USE_CASE, "taken.ifc", OTHER_BUILDING, "Architektur")
        created = await create_import_source(session, USE_CASE, "model.ifc", BUILDING, "Architektur")

        renamed = await rename_import_source(session, created.id, "taken.ifc")

        assert renamed.file_name == "taken.ifc"


class TestListing:
    """get_import_sources()"""

    async def test_lists_the_uploads_of_a_use_case(self, session):
        await find_or_create_import_source(session, USE_CASE, BUILDING, "a.ifc")
        await find_or_create_import_source(session, USE_CASE, OTHER_BUILDING, "b.ifc")

        listed = await get_import_sources(session, USE_CASE)

        assert {source.file_name for source in listed} == {"a.ifc", "b.ifc"}

    async def test_narrows_to_one_building_when_asked(self, session):
        """What the client shows next to the upload form: the models of the
        building that is selected, not of every building in the use case."""
        await find_or_create_import_source(session, USE_CASE, BUILDING, "a.ifc")
        await find_or_create_import_source(session, USE_CASE, OTHER_BUILDING, "b.ifc")

        listed = await get_import_sources(session, USE_CASE, BUILDING)

        assert [source.file_name for source in listed] == ["a.ifc"]

    async def test_says_nothing_about_another_use_case(self, session):
        await find_or_create_import_source(session, "another-use-case", BUILDING, "a.ifc")

        assert await get_import_sources(session, USE_CASE) == []


class TestDelete:
    """delete_import_source()"""

    async def test_forgets_the_upload(self, session):
        created = await create_import_source(session, USE_CASE, "model.ifc", BUILDING)

        await delete_import_source(session, created.id)

        assert await get_import_source(session, created.id) is None

    async def test_deleting_one_that_is_gone_is_not_an_error(self, session):
        await delete_import_source(session, "not-an-upload")
