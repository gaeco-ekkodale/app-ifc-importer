# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""Tests for the GraphDataModel schemas.

The wire format is what another service parses, so these tests pin the JSON
shape as much as the Python one.
"""
import json

import pytest
from pydantic import ValidationError

from src.models.graph_data_model import GraphDataModel, Node, NodeRef, NodeRelation


class TestNode:
    """Node schema."""

    def test_serializes_under_the_platform_s_field_names(self):
        node = Node(Id="GUID-1", ClassificationIdentifier="cls", Properties={"p": "v"})

        assert json.loads(node.model_dump_json(by_alias=True)) == {
            "Id": "GUID-1",
            "ClassificationIdentifier": "cls",
            "Properties": {"p": "v"},
        }

    def test_properties_default_to_empty(self):
        node = Node(Id="GUID-1", ClassificationIdentifier="cls")

        assert node.properties == {}

    def test_requires_an_id_and_a_classification(self):
        with pytest.raises(ValidationError):
            Node(Id="GUID-1")

        with pytest.raises(ValidationError):
            Node(ClassificationIdentifier="cls")

    def test_accepts_the_field_names_as_well_as_the_aliases(self):
        node = Node(id="GUID-1", classificationIdentifier="cls")

        assert node.id == "GUID-1"


class TestNodeRelation:
    """NodeRelation schema."""

    def test_serializes_both_ends_and_the_property_uri(self):
        relation = NodeRelation(
            Subject=NodeRef(Id="a", ClassificationIdentifier="A"),
            PropertyUri="http://example.org/hasPart",
            Object=NodeRef(Id="b", ClassificationIdentifier="B"),
        )

        assert json.loads(relation.model_dump_json(by_alias=True)) == {
            "Subject": {"Id": "a", "ClassificationIdentifier": "A"},
            "PropertyUri": "http://example.org/hasPart",
            "Object": {"Id": "b", "ClassificationIdentifier": "B"},
        }


class TestGraphDataModel:
    """GraphDataModel schema."""

    def test_round_trips_through_json(self, parsed_graph_data_model: GraphDataModel):
        payload = json.loads(parsed_graph_data_model.model_dump_json(by_alias=True))

        restored = GraphDataModel(**payload)

        assert restored == parsed_graph_data_model

    def test_parses_a_message_as_the_platform_sends_it(self):
        model = GraphDataModel(**{
            "UseCaseId": "uc-1",
            "Nodes": [{
                "Id": "1000000137",
                "ClassificationIdentifier": "https://ibpdi.org/ontology/2.0/Building",
                "Properties": {"https://ibpdi.org/ontology/2.0/Building/Name": "IBC"},
            }],
            "Relations": [],
        })

        assert model.useCaseId == "uc-1"
        assert model.nodes[0].properties == {
            "https://ibpdi.org/ontology/2.0/Building/Name": "IBC"
        }

    def test_nodes_and_relations_default_to_empty(self):
        model = GraphDataModel(UseCaseId="uc-1")

        assert model.nodes == []
        assert model.relations == []

    def test_requires_a_use_case(self):
        with pytest.raises(ValidationError):
            GraphDataModel(Nodes=[])

    def test_node_ref_names_the_node_by_its_identity(self, sample_ifc_node: Node):
        model = GraphDataModel(UseCaseId="uc-1", Nodes=[sample_ifc_node])

        reference = model.node_ref(sample_ifc_node)

        assert reference.id == sample_ifc_node.id
        assert reference.classificationIdentifier == sample_ifc_node.classificationIdentifier
