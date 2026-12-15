# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""Tests for the file reference every upload delivers next to its elements.

Against SQLite like the delivery tests: that the reference keeps its GUID, is
never shared and goes with its upload are promises about the identity tables.
"""
import json
import logging
import os

import pytest
import rdflib
from rdflib.namespace import RDFS

from src.building_attachment import BuildingAttachment
from src.features.identity.crud import create_import_source, delivered_by, relations_delivered_by
from src.file_reference import (
    FILE_RESOURCE_CLASS,
    IFC_MEDIA_TYPE,
    IS_ABOUT,
    PROPERTY_BASE,
    FileReference,
)
from src.ifc_file_archive import IfcFileArchive
from src.guideline_catalog import read_classification
from src.import_delivery import GraphDeliveryMayHaveOccurred, ImportDeliveryService

from tests.conftest import IFC_CLASS
from tests.test_ifc_file_archive import FakeS3
from tests.test_ifc_file_archive import FakeProducer as FakeKafkaProducer
from tests.test_import_delivery import (
    BUILDING_ID,
    USE_CASE,
    FakeProducer,
    GraphEventType,
    attachment_for,
    model,
    of_type,
    triples,
)

PROJECT_CLASS = f"{IFC_CLASS}IfcProject"
UPLOAD = "upload-1"
OTHER_UPLOAD = "upload-2"


@pytest.fixture
def producer():
    return FakeProducer()


@pytest.fixture
def service(producer):
    return ImportDeliveryService(producer, logging.getLogger("test"))


def reference(upload=UPLOAD, object_key="uc-1/b/upload-1/v1.ifc", etag="e1", name="model.ifc"):
    return FileReference(
        import_source_id=upload,
        bucket="ifc-files",
        object_key=object_key,
        etag=etag,
        trade="Architektur",
        file_name=name,
    )


def file_nodes(producer):
    return [
        event for event in of_type(producer, GraphEventType.NODE_UPSERTED)
        if event.payload.classificationIdentifier == FILE_RESOURCE_CLASS
    ]


def project_id(producer):
    return next(
        event.payload.id for event in of_type(producer, GraphEventType.NODE_UPSERTED)
        if event.payload.classificationIdentifier == PROJECT_CLASS
    )


async def publish(service, session, upload=UPLOAD, file=None, elements=("W1",)):
    parsed = model(*elements)
    return await service.deliver(
        session, USE_CASE, upload, parsed, attachment_for(parsed),
        trade="Architektur", file_reference=file,
    )


class TestDeliver:
    """deliver() with a file reference"""

    async def test_delivers_one_file_reference_about_the_ifc_project(
        self, session, service, producer
    ):
        result = await publish(service, session, file=reference())

        [node] = file_nodes(producer)
        assert result.file_node_id == node.payload.id
        assert (node.payload.id, IS_ABOUT, project_id(producer)) in triples(
            producer, GraphEventType.RELATION_UPSERTED
        )

    async def test_carries_where_the_file_is_and_what_it_is(self, session, service, producer):
        await publish(service, session, file=reference())

        [node] = file_nodes(producer)
        assert node.payload.properties == {
            PROPERTY_BASE + "Name": "model.ifc",
            PROPERTY_BASE + "mediaType": IFC_MEDIA_TYPE,
            PROPERTY_BASE + "sourceFormat": "ifc",
            PROPERTY_BASE + "elementKeyScheme": "ifc-globalid",
            PROPERTY_BASE + "importSourceId": UPLOAD,
            PROPERTY_BASE + "bucket": "ifc-files",
            PROPERTY_BASE + "objectKey": "uc-1/b/upload-1/v1.ifc",
            PROPERTY_BASE + "etag": "e1",
            PROPERTY_BASE + "trade": "Architektur",
            PROPERTY_BASE + "fileName": "model.ifc",
            PROPERTY_BASE + "Format": IFC_MEDIA_TYPE,
            PROPERTY_BASE + "FormatDetails": ".ifc",
            PROPERTY_BASE + "Link": "urn:gaeco:file-reference:" + node.payload.id,
        }

    async def test_two_uploads_sharing_an_ifc_project_get_one_each(
        self, session, service, producer
    ):
        first = await publish(service, session, UPLOAD, reference(UPLOAD))
        second = await publish(service, session, OTHER_UPLOAD, reference(OTHER_UPLOAD))

        assert first.file_node_id != second.file_node_id
        # Same building and discipline: the IfcProject is one node, about which both are.
        about = {
            subject for subject, predicate, _ in triples(producer, GraphEventType.RELATION_UPSERTED)
            if predicate == IS_ABOUT
        }
        assert about == {first.file_node_id, second.file_node_id}
        assert len({event.payload.id for event in file_nodes(producer)}) == 2

    async def test_republishing_keeps_the_guid_and_updates_the_version(
        self, session, service, producer
    ):
        first = await publish(service, session, file=reference())
        producer.published.clear()

        second = await publish(
            service, session, file=reference(object_key="uc-1/b/upload-1/v2.ifc", etag="e2")
        )

        assert second.file_node_id == first.file_node_id
        [node] = file_nodes(producer)
        assert node.payload.properties[PROPERTY_BASE + "objectKey"] == "uc-1/b/upload-1/v2.ifc"
        assert node.payload.properties[PROPERTY_BASE + "etag"] == "e2"
        assert of_type(producer, GraphEventType.NODE_DELETED) == []

    async def test_without_a_file_the_reference_is_withdrawn(self, session, service, producer):
        """A snapshot is complete: an upload without a stored file has no reference."""
        first = await publish(service, session, file=reference())
        producer.published.clear()

        second = await publish(service, session, file=None)

        assert second.file_node_id is None
        deleted = {event.payload.id for event in of_type(producer, GraphEventType.NODE_DELETED)}
        assert deleted == {first.file_node_id}

    async def test_refuses_the_file_of_another_upload(self, session, service):
        with pytest.raises(ValueError):
            await publish(service, session, UPLOAD, reference(OTHER_UPLOAD))

    async def test_without_any_reference_there_is_none(self, session, service, producer):
        result = await publish(service, session)

        assert result.file_node_id is None
        assert file_nodes(producer) == []

    async def test_settlement_failure_marks_a_published_reference_as_uncertain(
        self, session, service, producer, monkeypatch
    ):
        async def fail_settle(*_args):
            raise RuntimeError("Could not record delivered relations.")

        monkeypatch.setattr(service, "_settle", fail_settle)

        with pytest.raises(GraphDeliveryMayHaveOccurred) as delivery_error:
            await publish(service, session, file=reference())

        assert isinstance(delivery_error.value.__cause__, RuntimeError)
        [node] = file_nodes(producer)
        assert node.payload.properties[PROPERTY_BASE + "objectKey"] == reference().object_key


class TestWithdraw:
    """withdraw_all() - DELETE /imports/{id}"""

    async def test_removing_the_upload_removes_its_file_reference(
        self, session, service, producer
    ):
        result = await publish(service, session, file=reference())
        producer.published.clear()

        await service.withdraw_all(session, USE_CASE, UPLOAD)

        deleted = {event.payload.id for event in of_type(producer, GraphEventType.NODE_DELETED)}
        assert result.file_node_id in deleted
        assert await delivered_by(session, UPLOAD) == []

    async def test_the_other_upload_keeps_its_own(self, session, service, producer):
        await publish(service, session, UPLOAD, reference(UPLOAD))
        other = await publish(service, session, OTHER_UPLOAD, reference(OTHER_UPLOAD))
        producer.published.clear()

        await service.withdraw_all(session, USE_CASE, UPLOAD)

        deleted = {event.payload.id for event in of_type(producer, GraphEventType.NODE_DELETED)}
        assert other.file_node_id not in deleted
        assert other.file_node_id in {
            row.node_id for row in await delivered_by(session, OTHER_UPLOAD)
        }


class TestArchive:
    """IfcFileArchive.store/announce - the FileNodeId on the event"""

    @pytest.fixture
    def kafka(self):
        return FakeKafkaProducer()

    @pytest.fixture
    def archive(self, kafka):
        return IfcFileArchive(FakeS3(), "ifc-files", kafka, logging.getLogger("test"))

    async def test_announces_the_file_node_id(self, archive, kafka):
        stored = await archive.store(
            import_source_id=UPLOAD, use_case_id="uc-1", building_node_id="b",
            file_name="m.ifc", source_bucket="ifc-temp", source_key="m.ifc",
        )
        assert kafka.sent == []

        await archive.announce(
            stored, import_source_id=UPLOAD, use_case_id="uc-1", building_node_id="b",
            project_code="HQ", trade="ARC", file_name="m.ifc", file_node_id="node-1",
        )

        event = kafka.sent[0][2]
        assert event["FileNodeId"] == "node-1"
        assert event["ContentType"] == IFC_MEDIA_TYPE

    async def test_file_node_id_is_null_without_a_reference(self, archive, kafka):
        await archive.publish(
            import_source_id=UPLOAD, use_case_id="uc-1", building_node_id="b",
            project_code="HQ", trade="ARC", file_name="m.ifc",
            source_bucket="ifc-temp", source_key="m.ifc",
        )

        assert "FileNodeId" not in kafka.sent[0][2]



def guideline_classes(content: bytes):
    """The classifications of a ``.guideline`` file, read like a ``ClassificationUpserted``.

    Only identifiers are compared, so references (``$ref``) are not resolved.
    """
    document = json.loads(content.decode("utf-8-sig"))
    classes = {}
    for classification in document["Domain"]["Classifications"]["$values"]:
        content = {
            "Code": classification.get("Code"),
            "Identifier": classification.get("Identifier"),
            "Properties": [
                {
                    "Identifier": assigned.get("Identifier"),
                    "Property": assigned["PropertyAssignment"]["Property"],
                    "PropertySet": assigned.get("PropertySet"),
                }
                for assigned in classification["ClassificationProperties"]["$values"]
            ],
        }
        code, guideline_class = read_classification(content)
        classes[code] = guideline_class
    return classes


class TestOntologyFiles:
    """_docker/gaeco/mont-ifcfile.* - generated, and in step with src/file_reference.py"""

    ONTOLOGY_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "_docker", "gaeco")

    def read(self, name):
        path = os.path.join(self.ONTOLOGY_DIR, name)
        if not os.path.isfile(path):
            pytest.skip(f"{name} not found - the tests run outside a repository checkout")
        with open(path, "rb") as f:
            return f.read()

    def test_the_guideline_declares_the_class_with_the_properties_delivered(self):
        classes = guideline_classes(self.read("mont-ifcfile.guideline"))

        declared = classes["IfcFileResource"]
        assert declared.identifier == FILE_RESOURCE_CLASS
        # The AdapterHost recognises digital resources by this word in the classification name.
        assert b"\"IFC File (DigitalResource)\"" in self.read("mont-ifcfile.guideline")
        assert set(declared.properties.values()) == set(reference().properties("node-1"))

    def test_the_ontology_relates_the_class_to_the_ifc_project(self):
        graph = rdflib.Graph().parse(data=self.read("mont-ifcfile.ttl").decode("utf-8"), format="turtle")
        is_about = rdflib.URIRef(IS_ABOUT)

        assert {str(o) for o in graph.objects(is_about, RDFS.domain)} == {FILE_RESOURCE_CLASS}
        assert {str(o) for o in graph.objects(is_about, RDFS.range)} == {
            BuildingAttachment.DEFAULT_IFC_PROJECT_CLASS_TYPE
        }


class TestListing:
    """GET /imports - the file reference of every upload"""

    async def test_names_the_file_reference_of_an_upload(self, session, service):
        from src.access_rights import Caller
        from src.routes.imports import read_imports

        source = await create_import_source(session, USE_CASE, "model.ifc", BUILDING_ID, "Architektur")
        result = await publish(service, session, source.id, reference(source.id))
        await create_import_source(session, USE_CASE, "other.ifc", BUILDING_ID, "Architektur")

        listed = {row.file_name: row.file_node_id for row in await read_imports(USE_CASE, None, None, session, caller=Caller.unchecked())}

        assert listed == {"model.ifc": result.file_node_id, "other.ifc": None}
