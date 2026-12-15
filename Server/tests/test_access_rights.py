# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""Tests for the rights of a user on the uploads of a use case."""
import logging
from urllib.parse import quote

import pytest
from fastapi import HTTPException

from src.access_rights import (
    READ,
    WRITE,
    AccessRights,
    Caller,
    ClassificationRightsConsumer,
    UserGroupConsumer,
)
from src.file_reference import FILE_RESOURCE_CLASS, PROPERTY_BASE

from tests.conftest import KAFKA
from tests.test_service_topics import EOF, Message

USE_CASE = "3fa85f64-5717-4562-b3fc-2c963f66afa6"
OTHER_USE_CASE = "6f1c2a4e-0d3b-4c55-9a51-1b2c3d4e5f60"
PLANNERS = "0b7e9c1d-2f3a-4b5c-8d6e-7f8091a2b3c4"
VIEWERS = "1c8f0d2e-3a4b-4c5d-9e6f-8091a2b3c4d5"


def rights_key(use_case, group, classification=FILE_RESOURCE_CLASS):
    return "/".join([use_case, group, quote(classification, safe="-_.~")])


def rights(use_case, group, *entries, classification=FILE_RESOURCE_CLASS):
    return Message(rights_key(use_case, group, classification), "ClassificationRightsUpserted", {
        "UseCaseId": use_case,
        "UserGroupId": group,
        "ClassificationIdentifier": classification,
        "Properties": [{"PropertyIdentifier": PROPERTY_BASE + code, "Right": right} for code, right in entries],
    })


def group(group_id, path):
    return Message(group_id, "UserGroupUpserted", {"UserGroupId": group_id, "Name": path.strip("/"), "Path": path})


@pytest.fixture
def access():
    access = AccessRights()
    groups = UserGroupConsumer(KAFKA, logging.getLogger("test"), access)
    groups.handle_message(group(PLANNERS, "/Planners"))
    groups.handle_message(group(VIEWERS, "/Viewers"))
    groups.handle_message(EOF)
    return access


@pytest.fixture
def consumer(access):
    return ClassificationRightsConsumer(KAFKA, logging.getLogger("test"), access)


def caught_up(consumer, *messages):
    for message in messages:
        consumer.handle_message(message)
    consumer.handle_message(EOF)


class TestRights:
    def test_write_on_any_property_of_the_file_reference_is_the_write_right(self, access, consumer):
        caught_up(consumer, rights(USE_CASE, PLANNERS, ("Name", "Read"), ("ObjectKey", "Write")))

        caller = Caller(access, ["/Planners"])

        assert caller.has(USE_CASE, WRITE)
        assert not caller.has(OTHER_USE_CASE, READ)

    def test_the_strongest_right_of_the_groups_counts(self, access, consumer):
        caught_up(
            consumer,
            rights(USE_CASE, VIEWERS, ("Name", "Read")),
            rights(USE_CASE, PLANNERS, ("Name", "Write")),
        )

        assert Caller(access, ["/Viewers"]).has(USE_CASE, READ)
        assert not Caller(access, ["/Viewers"]).has(USE_CASE, WRITE)
        assert Caller(access, ["Viewers", "/Planners"]).has(USE_CASE, WRITE)

    def test_rights_on_other_classifications_do_not_count(self, access, consumer):
        caught_up(consumer, rights(USE_CASE, PLANNERS, ("Name", "Write"), classification="IfcWall"))

        assert not Caller(access, ["/Planners"]).has(USE_CASE, READ)

    def test_a_tombstone_or_an_unknown_right_takes_the_right(self, access, consumer):
        caught_up(
            consumer,
            rights(USE_CASE, PLANNERS, ("Name", "Write")),
            rights(USE_CASE, VIEWERS, ("Name", "Read")),
            Message(rights_key(USE_CASE, PLANNERS), "ClassificationRightsDeleted"),
            rights(USE_CASE, VIEWERS, ("Name", "Admin")),
        )

        assert not Caller(access, ["/Planners"]).has(USE_CASE, READ)
        assert not Caller(access, ["/Viewers"]).has(USE_CASE, READ)

    def test_a_body_naming_another_group_is_skipped(self, access, consumer, caplog):
        message = rights(USE_CASE, VIEWERS, ("Name", "Write"))
        message._key = rights_key(USE_CASE, PLANNERS).encode()

        caught_up(consumer, message)

        assert not Caller(access, ["/Planners"]).has(USE_CASE, READ)
        assert "Skipping" in caplog.text

    def test_an_unknown_group_has_no_right(self, access, consumer):
        caught_up(consumer, rights(USE_CASE, PLANNERS, ("Name", "Write")))

        assert not Caller(access, ["/Guests"]).has(USE_CASE, READ)
        assert not Caller(access, []).has(USE_CASE, READ)


class TestChecks:
    def test_no_right_is_403(self, access, consumer):
        caught_up(consumer, rights(USE_CASE, VIEWERS, ("Name", "Read")))

        with pytest.raises(HTTPException) as refused:
            Caller(access, ["/Viewers"]).require(USE_CASE, WRITE)

        assert refused.value.status_code == 403

    def test_a_missing_right_is_not_final_until_the_rights_have_caught_up(self, access, consumer):
        consumer.handle_message(rights(USE_CASE, PLANNERS, ("Name", "Write")))

        with pytest.raises(HTTPException) as refused:
            Caller(access, ["/Planners"]).require(USE_CASE, READ)

        assert refused.value.status_code == 503

    def test_unchecked_allows_everything(self):
        Caller.unchecked().require(USE_CASE, WRITE)

    async def test_the_uploads_of_a_use_case_need_the_read_right(self, access, consumer, session):
        from src.routes.imports import read_imports

        caught_up(consumer, rights(OTHER_USE_CASE, PLANNERS, ("Name", "Write")))

        with pytest.raises(HTTPException) as refused:
            await read_imports(USE_CASE, None, None, session, caller=Caller(access, ["/Planners"]))

        assert refused.value.status_code == 403
