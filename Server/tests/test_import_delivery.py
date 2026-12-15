# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""Tests for turning a parsed IFC model into graph events.

Run against SQLite rather than mocks for the identity half: the promise being
made is that an element keeps the GUID it was given, and that is a promise about
what a table actually holds across two uploads.
"""
import logging

import pytest

from src.building_attachment import Attachment, BuildingAttachment
from src.features.identity.crud import SourceNodeKey, delivered_by, relations_delivered_by
from src.graph_writer import GraphDeliveryError
from src.import_delivery import GraphDeliveryMayHaveOccurred, ImportDeliveryService
from src.models.graph_data_model import GraphDataModel, Node, NodeRef, NodeRelation

from tests import fake_graph
from tests.conftest import IFC_CLASS
from tests.fake_graph import FakeWriter

BUILDING_ID = "0f3c5a41-9d2e-4c7b-8a16-b5e2d8c41f90"
OTHER_BUILDING_ID = "7b91e0c2-1d44-4a09-9f22-3c7ab0e5d118"
USE_CASE = "uc-1"
UPLOAD = "upload-1"


class GraphEventType:
    """What the fake router reports, by the names these tests read best with."""

    NODE_UPSERTED = fake_graph.NODE_UPSERTED
    NODE_DELETED = fake_graph.NODE_WITHDRAWN
    RELATION_UPSERTED = fake_graph.RELATION_UPSERTED
    RELATION_DELETED = fake_graph.RELATION_WITHDRAWN


FakeProducer = FakeWriter


@pytest.fixture
def producer():
    return FakeProducer()


@pytest.fixture
def service(producer):
    return ImportDeliveryService(producer, logging.getLogger("test"))


def model(*element_ids: str, contains=None, ifc_building=False) -> GraphDataModel:
    """A parsed model: one IfcProject and the named elements.

    Args:
        contains: The elements the project is related to. All of them unless
            named - naming fewer drops edges while keeping both of their ends.
        ifc_building: Adds an IfcBuilding below the project, which the platform
            building is linked to.
    """
    project = Node(
        Id="GUID-PROJECT",
        ClassificationIdentifier=f"{IFC_CLASS}IfcProject",
        Properties={f"{IFC_CLASS}IfcProject/Name": "Test Project"},
    )
    nodes = [project] + [
        Node(
            Id=element_id,
            ClassificationIdentifier=f"{IFC_CLASS}IfcWall",
            Properties={f"{IFC_CLASS}IfcWall/Name": element_id},
        )
        for element_id in element_ids
    ]
    if ifc_building:
        nodes.append(Node(
            Id="GUID-IFCBUILDING",
            ClassificationIdentifier=f"{IFC_CLASS}IfcBuilding",
            Properties={f"{IFC_CLASS}IfcBuilding/Name": "Test Building"},
        ))
    relations = [
        NodeRelation(
            Subject=NodeRef(Id=project.id, ClassificationIdentifier=project.classificationIdentifier),
            PropertyUri="http://purl.org/dc/terms/hasPart",
            Object=NodeRef(Id=node.id, ClassificationIdentifier=node.classificationIdentifier),
        )
        for node in nodes[1:]
        if contains is None or node.id in contains or node.id == "GUID-IFCBUILDING"
    ]

    return GraphDataModel(UseCaseId=USE_CASE, Nodes=nodes, Relations=relations)


def attachment_for(parsed: GraphDataModel, building_id: str = BUILDING_ID) -> Attachment:
    return BuildingAttachment().attachment_for(parsed, building_id)


def of_type(producer, event_type):
    return [event for event in producer.published if event.event_type == event_type]


def ids_of(producer, classification: str = f"{IFC_CLASS}IfcWall"):
    """The GUIDs published for nodes of one class, by the name they were parsed with."""
    return {
        event.payload.properties[f"{classification}/Name"]: event.payload.id
        for event in of_type(producer, GraphEventType.NODE_UPSERTED)
        if event.payload.classificationIdentifier == classification
    }


def triples(producer, event_type):
    return {
        (event.payload.subject.id, event.payload.propertyUri, event.payload.object.id)
        for event in of_type(producer, event_type)
    }


class TestDeliver:
    """deliver()"""

    async def test_publishes_one_event_per_node(self, session, service, producer):
        await service.deliver(session, USE_CASE, UPLOAD, model("W1", "W2"), attachment_for(model("W1", "W2")))

        # The project and the two walls.
        assert len(of_type(producer, GraphEventType.NODE_UPSERTED)) == 3

    async def test_gives_every_node_a_guid_of_its_own(self, session, service, producer):
        """Not derived from the GlobalId: a derived ID would silently collide
        with another system that happened to use the same scheme."""
        parsed = model("W1")
        await service.deliver(session, USE_CASE, UPLOAD, parsed, attachment_for(parsed))

        ids = {event.payload.id for event in of_type(producer, GraphEventType.NODE_UPSERTED)}

        assert len(ids) == 3 - 1  # project + one wall
        assert "W1" not in ids
        assert "GUID-PROJECT" not in ids

    async def test_sends_every_node_before_any_relation(self, session, service, producer):
        """The contract asks for the nodes of a batch before the relations that use them."""
        parsed = model("W1", "W2")
        await service.deliver(session, USE_CASE, UPLOAD, parsed, attachment_for(parsed))

        types = [event.event_type for event in producer.published]
        last_node = max(i for i, t in enumerate(types) if t == GraphEventType.NODE_UPSERTED)
        first_relation = min(i for i, t in enumerate(types) if t == GraphEventType.RELATION_UPSERTED)

        assert last_node < first_relation

    async def test_attaches_the_model_to_the_building(self, session, service, producer):
        parsed = model("W1", ifc_building=True)
        await service.deliver(session, USE_CASE, UPLOAD, parsed, attachment_for(parsed))

        edges = [
            event for event in of_type(producer, GraphEventType.RELATION_UPSERTED)
            if BUILDING_ID in (event.payload.subject.id, event.payload.object.id)
        ]

        assert len(edges) == 1
        assert edges[0].payload.subject.id == BUILDING_ID
        assert edges[0].payload.object.id == ids_of(producer, f"{IFC_CLASS}IfcBuilding")["Test Building"]
        assert edges[0].payload.propertyUri == "http://gaeco.example.org/links#BuildingHasIfcBuilding"

    async def test_does_not_send_the_building_itself(self, session, service, producer):
        """The building is a node this service learned from the state topic. It
        already exists, and this service has nothing to say about its values -
        sending it would be asserting a name it has no authority over."""
        parsed = model("W1")
        await service.deliver(session, USE_CASE, UPLOAD, parsed, attachment_for(parsed))

        assert all(
            event.payload.id != BUILDING_ID
            for event in of_type(producer, GraphEventType.NODE_UPSERTED)
        )

    async def test_the_same_element_keeps_its_guid_across_uploads(self, session, service, producer):
        """Re-publishing a model updates the elements it already delivered
        instead of creating a second copy of each of them."""
        parsed = model("W1")
        await service.deliver(session, USE_CASE, UPLOAD, parsed, attachment_for(parsed))
        first = {event.payload.id for event in of_type(producer, GraphEventType.NODE_UPSERTED)}

        producer.published.clear()
        await service.deliver(session, USE_CASE, UPLOAD, parsed, attachment_for(parsed))
        second = {event.payload.id for event in of_type(producer, GraphEventType.NODE_UPSERTED)}

        assert first == second

    async def test_withdraws_what_the_model_no_longer_carries(self, session, service, producer):
        parsed = model("W1", "W2")
        await service.deliver(session, USE_CASE, UPLOAD, parsed, attachment_for(parsed))

        removed = {
            event.payload.id for event in of_type(producer, GraphEventType.NODE_UPSERTED)
            if event.payload.classificationIdentifier == f"{IFC_CLASS}IfcWall"
        }
        producer.published.clear()

        smaller = model("W1")
        result = await service.deliver(session, USE_CASE, UPLOAD, smaller, attachment_for(smaller))

        deletions = of_type(producer, GraphEventType.NODE_DELETED)

        assert result.withdrawn_node_count == 1
        assert len(deletions) == 1
        assert deletions[0].payload.id in removed

    async def test_forgets_a_withdrawn_element_only_after_publishing_it(
        self, session, service, producer
    ):
        """Forgetting first would leave a node in the graph that nothing here
        can name any more."""
        parsed = model("W1", "W2")
        await service.deliver(session, USE_CASE, UPLOAD, parsed, attachment_for(parsed))

        smaller = model("W1")
        await service.deliver(session, USE_CASE, UPLOAD, smaller, attachment_for(smaller))

        remaining = {
            SourceNodeKey(row.classification_identifier, row.source_id)
            for row in await delivered_by(session, UPLOAD)
        }

        assert SourceNodeKey(f"{IFC_CLASS}IfcWall", "W2") not in remaining
        assert SourceNodeKey(f"{IFC_CLASS}IfcWall", "W1") in remaining

    async def test_keeps_an_element_that_is_still_in_the_model(self, session, service, producer):
        parsed = model("W1")
        await service.deliver(session, USE_CASE, UPLOAD, parsed, attachment_for(parsed))
        producer.published.clear()

        result = await service.deliver(session, USE_CASE, UPLOAD, parsed, attachment_for(parsed))

        assert result.withdrawn_node_count == 0
        assert of_type(producer, GraphEventType.NODE_DELETED) == []

    async def test_rejects_a_missing_use_case(self, session, service):
        parsed = model("W1")

        with pytest.raises(ValueError, match="use case ID is required"):
            await service.deliver(session, "", UPLOAD, parsed, attachment_for(parsed))

    async def test_rejects_a_model_without_the_project_it_is_attached_by(
        self, session, service, producer
    ):
        """Refused before anything is written, rather than failing on the
        identity lookup once the nodes have their GUIDs."""
        parsed = model("W1")
        attachment = attachment_for(parsed)
        elsewhere = Attachment(
            building_node_id=attachment.building_node_id,
            project_key=SourceNodeKey(attachment.project_key.classification_identifier, "OTHER"),
            ifc_building_keys=attachment.ifc_building_keys,
            predicate=attachment.predicate,
            building_is_subject=attachment.building_is_subject,
        )

        with pytest.raises(ValueError, match="to attach to building"):
            await service.deliver(session, USE_CASE, UPLOAD, parsed, elsewhere)

        assert producer.published == []
        assert await delivered_by(session, UPLOAD) == []

    async def test_reports_a_batch_that_may_have_been_committed(self, session, service, producer):
        """The caller must then keep what the batch may name."""
        parsed = model("W1")
        producer.fail, producer.uncertain = True, True

        with pytest.raises(GraphDeliveryMayHaveOccurred):
            await service.deliver(session, USE_CASE, UPLOAD, parsed, attachment_for(parsed))

    async def test_writes_the_upload_as_one_snapshot_of_its_own_source(
        self, session, service, producer
    ):
        parsed = model("W1", ifc_building=True)
        result = await service.deliver(session, USE_CASE, UPLOAD, parsed, attachment_for(parsed))

        [(use_case, source, nodes, relations)] = producer.snapshots
        assert (use_case, source, result.batch_id) == (USE_CASE, UPLOAD, "batch-1")
        # project -> wall, project -> IfcBuilding, building -> IfcBuilding
        assert len(nodes) == 3 and len(relations) == 3

    async def test_forgets_nothing_when_the_publish_fails(self, session, service, producer):
        """A failed publish leaves the "before" of the diff as it was, so the
        retry withdraws what the failed attempt would have."""
        parsed = model("W1", "W2")
        await service.deliver(session, USE_CASE, UPLOAD, parsed, attachment_for(parsed))
        relations_before = await relations_delivered_by(session, UPLOAD)

        producer.fail = True
        smaller = model("W1", contains=[])

        with pytest.raises(GraphDeliveryError) as delivery_error:
            await service.deliver(session, USE_CASE, UPLOAD, smaller, attachment_for(smaller))
        assert not delivery_error.value.may_be_committed

        assert len(await delivered_by(session, UPLOAD)) == 3
        assert await relations_delivered_by(session, UPLOAD) == relations_before

        producer.fail = False
        result = await service.deliver(session, USE_CASE, UPLOAD, smaller, attachment_for(smaller))

        assert result.withdrawn_node_count == 1  # W2, and its edge with it
        assert result.withdrawn_relation_count == 1  # project -> W1, both of which stay


class TestRelations:
    """Edges a replacement no longer carries."""

    async def test_withdraws_an_edge_the_model_no_longer_carries(
        self, session, service, producer
    ):
        """Both ends are still there; the snapshot leaves out only the edge."""
        parsed = model("W1", "W2")
        await service.deliver(session, USE_CASE, UPLOAD, parsed, attachment_for(parsed))
        project = ids_of(producer, f"{IFC_CLASS}IfcProject")["Test Project"]
        wall = ids_of(producer)["W2"]
        producer.published.clear()

        fewer_edges = model("W1", "W2", contains=["W1"])
        result = await service.deliver(
            session, USE_CASE, UPLOAD, fewer_edges, attachment_for(fewer_edges)
        )

        assert triples(producer, GraphEventType.RELATION_DELETED) == {
            (project, "http://purl.org/dc/terms/hasPart", wall)
        }
        assert result.withdrawn_relation_count == 1
        assert of_type(producer, GraphEventType.NODE_DELETED) == []

    async def test_counts_the_edges_of_a_withdrawn_node_with_it(
        self, session, service, producer
    ):
        """The edge goes with the node; the client is told about the node only."""
        parsed = model("W1", "W2")
        await service.deliver(session, USE_CASE, UPLOAD, parsed, attachment_for(parsed))
        producer.published.clear()

        smaller = model("W1")
        result = await service.deliver(session, USE_CASE, UPLOAD, smaller, attachment_for(smaller))

        assert len(of_type(producer, GraphEventType.RELATION_DELETED)) == 1
        assert len(of_type(producer, GraphEventType.NODE_DELETED)) == 1
        assert (result.withdrawn_node_count, result.withdrawn_relation_count) == (1, 0)

    async def test_does_not_withdraw_an_edge_another_upload_still_asserts(
        self, session, service, producer
    ):
        """Two models of one building and discipline share the nodes, and with
        them the edges between them. One of them dropping an edge says nothing
        about the other."""
        both = model("W1")
        await service.deliver(
            session, USE_CASE, "upload-shell", both, attachment_for(both), trade="Architektur"
        )
        await service.deliver(
            session, USE_CASE, "upload-fitout", both, attachment_for(both), trade="Architektur"
        )
        producer.published.clear()

        without_edge = model("W1", contains=[])
        await service.deliver(
            session, USE_CASE, "upload-shell", without_edge, attachment_for(without_edge),
            trade="Architektur",
        )

        assert of_type(producer, GraphEventType.RELATION_DELETED) == []

        await service.deliver(
            session, USE_CASE, "upload-fitout", without_edge, attachment_for(without_edge),
            trade="Architektur",
        )

        assert len(of_type(producer, GraphEventType.RELATION_DELETED)) == 1

    async def test_records_what_the_upload_asserted(self, session, service, producer):
        parsed = model("W1", ifc_building=True)
        await service.deliver(session, USE_CASE, UPLOAD, parsed, attachment_for(parsed))

        recorded = await relations_delivered_by(session, UPLOAD)

        # The edges to the wall and to the IfcBuilding, and the one from the building.
        assert len(recorded) == 3
        assert recorded == triples(producer, GraphEventType.RELATION_UPSERTED)


class TestScope:
    """The same model published against more than one building."""

    async def test_a_second_building_gets_nodes_of_its_own(self, session, service, producer):
        """An IFC GlobalId is unique inside the file that carries it and nowhere
        else. Scoping the identity use-case-wide made the second building resolve
        to the first one's nodes: the upload republished GUIDs that were already
        in the graph and looked like it had done nothing."""
        parsed = model("W1")

        await service.deliver(
            session, USE_CASE, "upload-a", parsed, attachment_for(parsed), trade="Architektur"
        )
        first = {e.payload.id for e in of_type(producer, GraphEventType.NODE_UPSERTED)}
        producer.published.clear()

        await service.deliver(
            session, USE_CASE, "upload-b", parsed,
            attachment_for(parsed, OTHER_BUILDING_ID), trade="Architektur",
        )
        second = {e.payload.id for e in of_type(producer, GraphEventType.NODE_UPSERTED)}

        assert first.isdisjoint(second)
        assert len(second) == len(first)

    async def test_the_first_building_keeps_its_nodes(self, session, service, producer):
        """The rows used to change hands, leaving the first upload owning nothing -
        so removing it withdrew nothing and its model stayed in the graph."""
        parsed = model("W1")

        await service.deliver(
            session, USE_CASE, "upload-a", parsed, attachment_for(parsed), trade="Architektur"
        )
        await service.deliver(
            session, USE_CASE, "upload-b", parsed,
            attachment_for(parsed, OTHER_BUILDING_ID), trade="Architektur",
        )

        assert len(await delivered_by(session, "upload-a")) == 2  # project + wall

    async def test_another_discipline_of_the_same_building_is_separate(
        self, session, service, producer
    ):
        parsed = model("W1")

        await service.deliver(
            session, USE_CASE, "upload-a", parsed, attachment_for(parsed), trade="Architektur"
        )
        first = {e.payload.id for e in of_type(producer, GraphEventType.NODE_UPSERTED)}
        producer.published.clear()

        await service.deliver(
            session, USE_CASE, "upload-s", parsed, attachment_for(parsed), trade="Statik"
        )
        second = {e.payload.id for e in of_type(producer, GraphEventType.NODE_UPSERTED)}

        assert first.isdisjoint(second)

    async def test_a_second_file_of_the_same_scope_shares_the_nodes(
        self, session, service, producer
    ):
        """A shell and a fit-out exported from one authoring model describe the
        same elements, so they resolve to the same nodes rather than two copies."""
        shell = model("W1")
        fitout = model("W1", "W2")

        await service.deliver(
            session, USE_CASE, "upload-shell", shell, attachment_for(shell), trade="Architektur"
        )
        first = {e.payload.id for e in of_type(producer, GraphEventType.NODE_UPSERTED)}
        producer.published.clear()

        await service.deliver(
            session, USE_CASE, "upload-fitout", fitout, attachment_for(fitout), trade="Architektur"
        )
        second = {e.payload.id for e in of_type(producer, GraphEventType.NODE_UPSERTED)}

        assert first.issubset(second)


class TestSharedNodes:
    """Nodes more than one upload of the same building and discipline delivers.

    The IfcProject, the site, the building and the storeys are in every model of
    a building, and resolve to one node on purpose. They used to belong to
    whichever upload ran last - removing that one withdrew them from under every
    other model, and the one that delivered them first no longer knew it had.
    """

    @staticmethod
    async def _shell_and_fitout(service, session, producer):
        """Two models sharing the project and W1; only the fit-out has W2."""
        shell = model("W1")
        fitout = model("W1", "W2")

        await service.deliver(
            session, USE_CASE, "upload-shell", shell, attachment_for(shell), trade="Architektur"
        )
        await service.deliver(
            session, USE_CASE, "upload-fitout", fitout, attachment_for(fitout), trade="Architektur"
        )
        guids = ids_of(producer)
        producer.published.clear()

        return guids

    async def test_the_earlier_upload_keeps_track_of_what_it_delivered(
        self, session, service, producer
    ):
        await self._shell_and_fitout(service, session, producer)

        assert len(await delivered_by(session, "upload-shell")) == 2  # project + W1
        assert len(await delivered_by(session, "upload-fitout")) == 3

    async def test_removing_one_upload_leaves_what_another_still_delivers(
        self, session, service, producer
    ):
        await self._shell_and_fitout(service, session, producer)

        withdrawn = await service.withdraw_all(session, USE_CASE, "upload-shell")

        assert withdrawn == 0
        assert of_type(producer, GraphEventType.NODE_DELETED) == []
        assert await delivered_by(session, "upload-shell") == []
        assert len(await delivered_by(session, "upload-fitout")) == 3

    async def test_keeps_the_edge_to_the_building_while_another_upload_asserts_it(
        self, session, service, producer
    ):
        """Both models link the building to the shared IfcBuilding by the same
        edge, and it stays until neither of them does."""
        for upload in ("upload-shell", "upload-fitout"):
            parsed = model("W1", ifc_building=True)
            await service.deliver(
                session, USE_CASE, upload, parsed, attachment_for(parsed), trade="Architektur"
            )
        producer.published.clear()

        await service.withdraw_all(session, USE_CASE, "upload-shell")

        assert of_type(producer, GraphEventType.RELATION_DELETED) == []

    async def test_withdraws_an_edge_between_shared_nodes_only_it_asserted(
        self, session, service, producer
    ):
        """The nodes stay, but nothing else says they are related."""
        shell = model("W1")
        fitout = model("W1", contains=[])

        await service.deliver(
            session, USE_CASE, "upload-shell", shell, attachment_for(shell), trade="Architektur"
        )
        project = ids_of(producer, f"{IFC_CLASS}IfcProject")["Test Project"]
        wall = ids_of(producer)["W1"]
        await service.deliver(
            session, USE_CASE, "upload-fitout", fitout, attachment_for(fitout), trade="Architektur"
        )
        producer.published.clear()

        await service.withdraw_all(session, USE_CASE, "upload-shell")

        assert triples(producer, GraphEventType.RELATION_DELETED) == {
            (project, "http://purl.org/dc/terms/hasPart", wall)
        }
        assert of_type(producer, GraphEventType.NODE_DELETED) == []

    async def test_replacing_one_upload_leaves_what_another_still_delivers(
        self, session, service, producer
    ):
        await self._shell_and_fitout(service, session, producer)

        emptier = model()
        result = await service.deliver(
            session, USE_CASE, "upload-shell", emptier, attachment_for(emptier),
            trade="Architektur",
        )

        assert result.withdrawn_node_count == 0
        assert of_type(producer, GraphEventType.NODE_DELETED) == []
        assert len(await delivered_by(session, "upload-shell")) == 1  # the project
        assert len(await delivered_by(session, "upload-fitout")) == 3

    async def test_withdraws_a_shared_node_once_the_last_upload_lets_go(
        self, session, service, producer
    ):
        guids = await self._shell_and_fitout(service, session, producer)

        await service.withdraw_all(session, USE_CASE, "upload-shell")
        withdrawn = await service.withdraw_all(session, USE_CASE, "upload-fitout")

        deleted = {event.payload.id for event in of_type(producer, GraphEventType.NODE_DELETED)}

        assert withdrawn == 3
        assert {guids["W1"], guids["W2"]} <= deleted

    async def test_what_the_other_upload_keeps_keeps_its_guid(
        self, session, service, producer
    ):
        guids = await self._shell_and_fitout(service, session, producer)

        await service.withdraw_all(session, USE_CASE, "upload-shell")
        fitout = model("W1", "W2")
        await service.deliver(
            session, USE_CASE, "upload-fitout", fitout, attachment_for(fitout), trade="Architektur"
        )

        assert ids_of(producer) == guids


class TestWithdrawAll:
    """withdraw_all()"""

    async def test_deletes_everything_the_upload_delivered(self, session, service, producer):
        parsed = model("W1", "W2")
        await service.deliver(session, USE_CASE, UPLOAD, parsed, attachment_for(parsed))
        delivered = {
            event.payload.id for event in of_type(producer, GraphEventType.NODE_UPSERTED)
        }
        producer.published.clear()

        withdrawn = await service.withdraw_all(session, USE_CASE, UPLOAD)

        deleted = {event.payload.id for event in of_type(producer, GraphEventType.NODE_DELETED)}

        assert withdrawn == len(delivered)
        assert deleted == delivered
        assert await delivered_by(session, UPLOAD) == []
        assert await relations_delivered_by(session, UPLOAD) == set()

    async def test_publishes_nothing_when_nothing_was_delivered(self, session, service, producer):
        assert await service.withdraw_all(session, USE_CASE, "never-used") == 0
        assert producer.published == []
