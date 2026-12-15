# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""Tests for the readers of the guideline, ontology and use case topics.

What matters: messages are read as the contract says (``ce_type``, the key as the
identity, a tombstone by its empty value), a message that cannot be read is
skipped without stopping the rest, and a catalog counts as complete only at the
end of the committed data.
"""
import json
import logging
from urllib.parse import quote

import pytest
from confluent_kafka import KafkaError, KafkaException

from src import kafka_settings
from src.guideline_catalog import Guidelines
from src.guideline_consumer import GuidelineConsumer
from src.ontology_consumer import OntologyConsumer
from src.ontology_relations import OntologyRelations
from src.usecase_consumer import UseCaseConsumer, UseCases

from tests.conftest import IFC, IFC_CLASSIFICATIONS, KAFKA, classification

EX = "https://example.org/"
USE_CASE = "3fa85f64-5717-4562-b3fc-2c963f66afa6"


class Message:
    """Just enough of a confluent-kafka message."""

    def __init__(self, key, ce_type=None, body=None, error=None, offset=0):
        self._key = key.encode() if key is not None else None
        self._headers = [("ce_type", ce_type.encode())] if ce_type else []
        self._value = body if body is None or isinstance(body, bytes) else json.dumps(body).encode()
        self._error = error
        self._offset = offset

    def key(self):
        return self._key

    def headers(self):
        return self._headers

    def value(self):
        return self._value

    def error(self):
        return self._error

    def offset(self):
        return self._offset


class Error:
    def __init__(self, code):
        self._code = code

    def code(self):
        return self._code


EOF = Message(None, error=Error(KafkaError._PARTITION_EOF))


def classification_key(guideline_id, identifier):
    return f"classification/{quote(guideline_id, safe='')}/{quote(identifier, safe='')}"


def classification_upserted(guideline_id, content):
    return Message(
        classification_key(guideline_id, content["Identifier"]),
        "ClassificationUpserted",
        {"GuidelineId": guideline_id, "Classification": content},
    )


def guideline_upserted(guideline_id):
    return Message(f"guideline/{guideline_id}", "GuidelineUpserted", {
        "GuidelineId": guideline_id, "Version": 1, "Name": guideline_id, "Guideline": {}, "Domain": {},
    })


@pytest.fixture
def guidelines():
    return GuidelineConsumer(KAFKA, logging.getLogger("test"), Guidelines())


@pytest.fixture
def ontologies():
    return OntologyConsumer(KAFKA, logging.getLogger("test"), OntologyRelations())


@pytest.fixture
def use_cases():
    return UseCaseConsumer(KAFKA, logging.getLogger("test"), UseCases())


class TestConfiguration:
    def test_reads_committed_data_to_its_end_as_app_ifc(self, guidelines):
        config = kafka_settings.reader_config(KAFKA, guidelines.KIND)

        assert config["group.id"] == "app-ifc-importer.guidelines"
        assert config["isolation.level"] == "read_committed"
        assert config["enable.partition.eof"] is True
        assert config["enable.auto.commit"] is False
        assert config["sasl.mechanism"] == "OAUTHBEARER"
        assert config["sasl.oauthbearer.scope"] == "kafka"


class TestGuidelines:
    def test_an_upserted_classification_becomes_available(self, guidelines):
        guidelines.handle_message(guideline_upserted("ifc"))
        for content in IFC_CLASSIFICATIONS:
            guidelines.handle_message(classification_upserted("ifc", content))

        wall = guidelines.guidelines.class_for("IfcWall")
        assert wall.identifier == f"{IFC}class/IfcWall"
        assert wall.property_for("Pset_WallCommon", "IsExternal") == f"{IFC}prop/IsExternal"

    def test_a_tombstone_of_a_classification_removes_it(self, guidelines):
        content = classification("IfcWall", [])
        guidelines.handle_message(classification_upserted("ifc", content))

        guidelines.handle_message(Message(classification_key("ifc", content["Identifier"]), "ClassificationDeleted"))

        assert guidelines.guidelines.class_for("IfcWall") is None

    def test_a_tombstone_of_a_guideline_takes_its_classifications(self, guidelines):
        guidelines.handle_message(guideline_upserted("ifc"))
        for content in IFC_CLASSIFICATIONS:
            guidelines.handle_message(classification_upserted("ifc", content))

        guidelines.handle_message(Message("guideline/ifc", None))

        assert guidelines.guidelines.is_empty

    def test_referenced_only_removes_the_classification(self, guidelines):
        content = classification("IfcWall", [])
        guidelines.handle_message(classification_upserted("ifc", content))

        guidelines.handle_message(classification_upserted("ifc", {**content, "ReferencedOnly": True}))

        assert guidelines.guidelines.class_for("IfcWall") is None

    def test_a_body_naming_another_guideline_is_skipped(self, guidelines, caplog):
        message = classification_upserted("ifc", classification("IfcWall", []))
        message._key = classification_key("other", f"{IFC}class/IfcWall").encode()

        guidelines.handle_message(message)

        assert guidelines.guidelines.class_for("IfcWall") is None
        assert "names guideline ifc" in caplog.text

    @pytest.mark.parametrize("ce_type", [None, "SomethingNew"])
    def test_an_unknown_type_is_skipped_quietly(self, guidelines, ce_type):
        guidelines.handle_message(Message("guideline/ifc", ce_type, {"GuidelineId": "ifc"}))

        assert guidelines.guidelines.counts() == (0, 0)

    def test_an_unreadable_body_does_not_stop_the_reader(self, guidelines, caplog):
        guidelines.handle_message(Message("guideline/ifc", "GuidelineUpserted", b"{not json"))
        guidelines.handle_message(classification_upserted("ifc", classification("IfcWall", [])))

        assert guidelines.guidelines.class_for("IfcWall") is not None
        assert "Skipping" in caplog.text


class TestOntologies:
    RELATIONS = [{"Subjects": [f"{EX}Space"], "PropertyUri": f"{EX}contains", "Objects": [f"{EX}Wall"]}]

    def test_an_upsert_makes_its_object_properties_available(self, ontologies):
        ontologies.handle_message(Message("o-1", "OntologyUpserted", {"OntologyId": "o-1", "Name": "x", "Relations": self.RELATIONS}))

        assert ontologies.relations.property_for(f"{EX}Space", f"{EX}Wall") == f"{EX}contains"

    def test_a_tombstone_deletes_the_ontology(self, ontologies):
        ontologies.handle_message(Message("o-1", "OntologyUpserted", {"OntologyId": "o-1", "Name": "x", "Relations": self.RELATIONS}))

        ontologies.handle_message(Message("o-1", "OntologyDeleted"))

        assert ontologies.relations.is_empty


class TestUseCases:
    def test_tells_the_listeners_what_appears_and_goes(self, use_cases):
        seen = []
        use_cases.use_cases.upserted.append(lambda uc: seen.append(("+", uc)))
        use_cases.use_cases.deleted.append(lambda uc: seen.append(("-", uc)))

        use_cases.handle_message(Message(USE_CASE, "UseCaseUpserted", {"UseCaseId": USE_CASE, "Name": "Building"}))
        use_cases.handle_message(Message(USE_CASE, "UseCaseUpserted", {"UseCaseId": USE_CASE, "Name": "Renamed"}))
        use_cases.handle_message(Message(USE_CASE, "UseCaseDeleted"))

        assert seen == [("+", USE_CASE), ("-", USE_CASE)]

    def test_knows_the_name(self, use_cases):
        use_cases.handle_message(Message(USE_CASE, "UseCaseUpserted", {"UseCaseId": USE_CASE, "Name": "Building"}))

        assert use_cases.use_cases.name_of(USE_CASE) == "Building"


class TestCatchingUp:
    def test_is_complete_only_at_the_end_of_the_committed_data(self, guidelines):
        guidelines.handle_message(classification_upserted("ifc", classification("IfcWall", [])))
        assert not guidelines.guidelines.is_caught_up

        guidelines.handle_message(EOF)

        assert guidelines.guidelines.is_caught_up

    async def test_a_missing_topic_is_nothing_to_catch_up_with(self, guidelines, monkeypatch):
        class Consumer:
            def assign(self, partitions):
                pass

            def consume(self, count, timeout):
                return [Message(None, error=Error(KafkaError.UNKNOWN_TOPIC_OR_PART))]

            def close(self):
                pass

        sleeps = []

        async def sleep(delay):
            sleeps.append(delay)
            if len(sleeps) == 3:
                raise KeyboardInterrupt

        monkeypatch.setattr(guidelines, "create_consumer", Consumer)
        monkeypatch.setattr("src.replay_consumer.asyncio.sleep", sleep)

        with pytest.raises(KeyboardInterrupt):
            await guidelines.consume()

        assert guidelines.guidelines.is_caught_up
        assert sleeps == [1.0, 2.0, 4.0]

    def test_any_other_error_restarts_the_reader(self, guidelines):
        with pytest.raises(KafkaException):
            guidelines.handle_message(Message(None, error=Error(KafkaError._TRANSPORT)))
