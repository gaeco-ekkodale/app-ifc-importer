# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""Tests for the edge tying an uploaded model to its building.

Replaces the merger tests. The merger added the building to the parsed model as
a node, because the receiver used to resolve a relation only against the nodes
in the same message. Under the event contract a relation names its ends by their
GUIDs and the receiver parks an edge until both have arrived, so only the edge is
produced - and the building, which this service does not own, is left alone.
"""
import logging

import pytest

from src.building_attachment import BuildingAttachment
from src.features.identity.crud import SourceNodeKey
from src.models.graph_data_model import GraphDataModel, Node

from tests.conftest import IFC_CLASS

BUILDING_ID = "0f3c5a41-9d2e-4c7b-8a16-b5e2d8c41f90"
IFC_PROJECT_CLASS = f"{IFC_CLASS}IfcProject"
IFC_BUILDING_CLASS = f"{IFC_CLASS}IfcBuilding"


def model_with_project() -> GraphDataModel:
    return GraphDataModel(
        UseCaseId="uc-1",
        Nodes=[
            Node(
                Id="GUID-PROJECT",
                ClassificationIdentifier=IFC_PROJECT_CLASS,
                Properties={f"{IFC_PROJECT_CLASS}/Name": "Test Project"},
            ),
            Node(
                Id="GUID-BUILDING",
                ClassificationIdentifier=IFC_BUILDING_CLASS,
                Properties={},
            ),
            Node(
                Id="GUID-WALL",
                ClassificationIdentifier=f"{IFC_CLASS}IfcWall",
                Properties={},
            ),
        ],
    )


@pytest.fixture
def rule():
    return BuildingAttachment(logger=logging.getLogger("test"))


class TestConstruction:
    """__init__()"""

    def test_rejects_an_unknown_direction(self):
        with pytest.raises(ValueError, match="Invalid direction"):
            BuildingAttachment(direction="sideways")

    def test_rejects_an_empty_predicate(self):
        with pytest.raises(ValueError, match="predicate must not be empty"):
            BuildingAttachment(predicate="   ")


class TestAttachmentFor:
    """attachment_for()"""

    def test_names_the_ifc_project_of_the_model(self, rule):
        attachment = rule.attachment_for(model_with_project(), BUILDING_ID)

        assert attachment.project_key == SourceNodeKey(IFC_PROJECT_CLASS, "GUID-PROJECT")

    def test_links_the_building_to_every_ifc_building_by_the_declared_edge(self, rule):
        model = model_with_project()
        model.nodes.append(Node(Id="GUID-ANNEX", ClassificationIdentifier=IFC_BUILDING_CLASS))

        attachment = rule.attachment_for(model, BUILDING_ID)

        assert attachment.ifc_building_keys == (
            SourceNodeKey(IFC_BUILDING_CLASS, "GUID-BUILDING"),
            SourceNodeKey(IFC_BUILDING_CLASS, "GUID-ANNEX"),
        )
        assert attachment.predicate == "http://gaeco.example.org/links#BuildingHasIfcBuilding"

    def test_a_model_without_an_ifc_building_is_not_linked(self, rule):
        model = model_with_project()
        model.nodes[:] = [node for node in model.nodes if node.classificationIdentifier != IFC_BUILDING_CLASS]

        attachment = rule.attachment_for(model, BUILDING_ID)

        assert attachment.ifc_building_keys == ()

    def test_carries_the_building_guid_unchanged(self, rule):
        """It came from the state topic. This service neither assigns it nor has
        a source identifier for it."""
        attachment = rule.attachment_for(model_with_project(), BUILDING_ID)

        assert attachment.building_node_id == BUILDING_ID

    def test_makes_the_building_the_subject_by_default(self, rule):
        """Which end is the subject decides the partition the event lands in, so
        it is part of the contract rather than a detail."""
        attachment = rule.attachment_for(model_with_project(), BUILDING_ID)

        assert attachment.building_is_subject

    def test_can_point_the_other_way(self):
        rule = BuildingAttachment(direction="object_to_subject")

        attachment = rule.attachment_for(model_with_project(), BUILDING_ID)

        assert not attachment.building_is_subject

    def test_uses_the_configured_predicate(self):
        rule = BuildingAttachment(predicate="https://example.org/hasModel")

        attachment = rule.attachment_for(model_with_project(), BUILDING_ID)

        assert attachment.predicate == "https://example.org/hasModel"

    def test_rejects_a_model_without_an_ifc_project(self, rule):
        """There is nothing to attach the building to, and publishing the
        elements without the edge would leave them hanging in the graph."""
        model = GraphDataModel(UseCaseId="uc-1", Nodes=[
            Node(Id="GUID-WALL", ClassificationIdentifier=f"{IFC_CLASS}IfcWall"),
        ])

        with pytest.raises(ValueError, match="No IfcProject node found"):
            rule.attachment_for(model, BUILDING_ID)

    def test_rejects_a_missing_building(self, rule):
        with pytest.raises(ValueError, match="building node id is required"):
            rule.attachment_for(model_with_project(), "")
