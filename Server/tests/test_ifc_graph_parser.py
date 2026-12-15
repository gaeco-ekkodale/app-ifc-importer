# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""
Integration tests for IfcGraphParser using the demo IFC file.

Tests cover:
- Successful parsing produces a non-empty graph.
- Expected IFC entity types are present (IfcProject, IfcSite, IfcBuilding, etc.).
- Edges exist representing key relationships.
- Nodes carry expected properties (GlobalId, Name).
- Graph structural consistency (edge targets reference existing nodes).
- Error handling for invalid / missing files.
"""
import os
import uuid

import pytest

from src.ifc_graph_parser import IfcGraphParser, IfcNode, IfcEdge
from src.ontology_relations import OntologyRelations, read_object_properties
from tests.conftest import IFC, IFC_RELATIONS


# ---------------------------------------------------------------------------
# Markers
# ---------------------------------------------------------------------------
pytestmark = pytest.mark.integration


# ===========================================================================
# Basic parsing
# ===========================================================================

class TestParsingProducesNonEmptyGraph:
    """Parsing the demo IFC file must produce a non-empty node dictionary."""

    def test_nodes_dict_is_not_empty(self, parsed_ifc_parser: IfcGraphParser):
        assert len(parsed_ifc_parser.nodes) > 0, "Parsed graph must contain at least one node."

    def test_global_id_map_is_not_empty(self, parsed_ifc_parser: IfcGraphParser):
        assert len(parsed_ifc_parser.global_id_to_node_id) > 0

    def test_parse_returns_nodes_dict(self, sample_ifc_path: str):
        """parse() should return the nodes dictionary."""
        parser = IfcGraphParser(sample_ifc_path)
        result = parser.parse()
        assert isinstance(result, dict)
        assert len(result) > 0


# ===========================================================================
# Expected node types
# ===========================================================================

class TestExpectedNodeTypes:
    """The demo IFC file contains specific spatial / building element types."""

    @pytest.mark.parametrize(
        "expected_type",
        [
            "IfcProject",
            "IfcSite",
            "IfcBuilding",
            "IfcBuildingStorey",
            "IfcWall",
            "IfcOpeningElement",
            "IfcWindow",
        ],
    )
    def test_contains_expected_type(self, parsed_ifc_parser: IfcGraphParser, expected_type: str):
        types_found = parsed_ifc_parser.get_all_element_types()
        assert expected_type in types_found, (
            f"Expected IFC type '{expected_type}' not found. Types present: {types_found}"
        )

    def test_exactly_one_project(self, parsed_ifc_parser: IfcGraphParser):
        projects = parsed_ifc_parser.get_elements_by_type("IfcProject")
        assert len(projects) == 1

    def test_exactly_one_site(self, parsed_ifc_parser: IfcGraphParser):
        sites = parsed_ifc_parser.get_elements_by_type("IfcSite")
        assert len(sites) == 1

    def test_exactly_one_building(self, parsed_ifc_parser: IfcGraphParser):
        buildings = parsed_ifc_parser.get_elements_by_type("IfcBuilding")
        assert len(buildings) == 1

    def test_exactly_one_storey(self, parsed_ifc_parser: IfcGraphParser):
        storeys = parsed_ifc_parser.get_elements_by_type("IfcBuildingStorey")
        assert len(storeys) == 1

    def test_exactly_one_wall(self, parsed_ifc_parser: IfcGraphParser):
        walls = parsed_ifc_parser.get_elements_by_type("IfcWall")
        assert len(walls) == 1

    def test_exactly_one_opening(self, parsed_ifc_parser: IfcGraphParser):
        openings = parsed_ifc_parser.get_elements_by_type("IfcOpeningElement")
        assert len(openings) == 1

    def test_exactly_one_window(self, parsed_ifc_parser: IfcGraphParser):
        windows = parsed_ifc_parser.get_elements_by_type("IfcWindow")
        assert len(windows) == 1


# ===========================================================================
# Edges / Relationships
# ===========================================================================

class TestEdgesExist:
    """Edges must be present representing the spatial hierarchy and element relationships."""

    def test_at_least_one_node_has_edges(self, parsed_ifc_parser: IfcGraphParser):
        nodes_with_edges = [n for n in parsed_ifc_parser.nodes.values() if n.edges]
        assert len(nodes_with_edges) > 0, "At least one node must have outgoing edges."

    def test_project_has_edge_to_site(self, parsed_ifc_parser: IfcGraphParser):
        """IfcProject -> IfcSite via IfcRelAggregates."""
        projects = parsed_ifc_parser.get_elements_by_type("IfcProject")
        assert len(projects) == 1
        project = projects[0]
        assert len(project.edges) > 0, "IfcProject must have at least one edge (to IfcSite)."

        # The target of the edge should be the IfcSite
        sites = parsed_ifc_parser.get_elements_by_type("IfcSite")
        assert len(sites) == 1
        site_id = sites[0].id
        child_ids = [e.child_id for e in project.edges]
        assert site_id in child_ids, "IfcProject must have an edge to the IfcSite node."

    def test_site_has_edge_to_building(self, parsed_ifc_parser: IfcGraphParser):
        sites = parsed_ifc_parser.get_elements_by_type("IfcSite")
        buildings = parsed_ifc_parser.get_elements_by_type("IfcBuilding")
        site = sites[0]
        building_id = buildings[0].id
        child_ids = [e.child_id for e in site.edges]
        assert building_id in child_ids, "IfcSite must have an edge to IfcBuilding."

    def test_building_has_edge_to_storey(self, parsed_ifc_parser: IfcGraphParser):
        buildings = parsed_ifc_parser.get_elements_by_type("IfcBuilding")
        storeys = parsed_ifc_parser.get_elements_by_type("IfcBuildingStorey")
        building = buildings[0]
        storey_id = storeys[0].id
        child_ids = [e.child_id for e in building.edges]
        assert storey_id in child_ids, "IfcBuilding must have an edge to IfcBuildingStorey."

    def test_storey_has_edge_to_wall(self, parsed_ifc_parser: IfcGraphParser):
        storeys = parsed_ifc_parser.get_elements_by_type("IfcBuildingStorey")
        walls = parsed_ifc_parser.get_elements_by_type("IfcWall")
        storey = storeys[0]
        wall_id = walls[0].id
        child_ids = [e.child_id for e in storey.edges]
        assert wall_id in child_ids, "IfcBuildingStorey must have an edge to IfcWall."

    def test_wall_has_edge_to_opening(self, parsed_ifc_parser: IfcGraphParser):
        walls = parsed_ifc_parser.get_elements_by_type("IfcWall")
        openings = parsed_ifc_parser.get_elements_by_type("IfcOpeningElement")
        wall = walls[0]
        opening_id = openings[0].id
        child_ids = [e.child_id for e in wall.edges]
        assert opening_id in child_ids, "IfcWall must have an edge to IfcOpeningElement."

    def test_opening_has_edge_to_window(self, parsed_ifc_parser: IfcGraphParser):
        openings = parsed_ifc_parser.get_elements_by_type("IfcOpeningElement")
        windows = parsed_ifc_parser.get_elements_by_type("IfcWindow")
        opening = openings[0]
        window_id = windows[0].id
        child_ids = [e.child_id for e in opening.edges]
        assert window_id in child_ids, "IfcOpeningElement must have an edge to IfcWindow."

    def test_edges_remember_the_ifc_relationship_they_came_from(
        self, parsed_ifc_parser: IfcGraphParser
    ):
        """What an edge is published as is the ontology's to say; the edge
        itself only records where in the IFC it was read."""
        found = {
            (node.ifc_type, parsed_ifc_parser.nodes[edge.child_id].ifc_type): edge.predicate
            for node in parsed_ifc_parser.nodes.values()
            for edge in node.edges
        }

        assert found == {
            ("IfcProject", "IfcSite"): "IfcRelAggregates",
            ("IfcSite", "IfcBuilding"): "IfcRelAggregates",
            ("IfcBuilding", "IfcBuildingStorey"): "IfcRelAggregates",
            ("IfcBuildingStorey", "IfcWall"): "IfcRelContainedInSpatialStructure",
            ("IfcBuildingStorey", "IfcWindow"): "IfcRelContainedInSpatialStructure",
            ("IfcWall", "IfcOpeningElement"): "IfcRelVoidsElement",
            ("IfcOpeningElement", "IfcWindow"): "IfcRelFillsElement",
        }

    def test_total_edge_count(self, parsed_ifc_parser: IfcGraphParser):
        """The demo file should produce a specific number of edges.
        
        Hierarchy: Project->Site->Building->Storey->Wall->Opening->Window
        Plus Storey->Window (contained in spatial structure).
        Expected: 7 edges (6 along the hierarchy + 1 for window in storey).
        Note: The window may or may not duplicate depending on parser dedup.
        """
        total_edges = sum(len(n.edges) for n in parsed_ifc_parser.nodes.values())
        # At minimum: Project->Site, Site->Building, Building->Storey,
        # Storey->Wall, Wall->Opening, Opening->Window = 6
        # Storey may also have direct edge to Window = 7
        assert total_edges >= 6, f"Expected at least 6 edges, got {total_edges}."


# ===========================================================================
# Node properties
# ===========================================================================

class TestNodeProperties:
    """Nodes must carry expected IFC properties."""

    def test_project_has_global_id(self, parsed_ifc_parser: IfcGraphParser):
        project = parsed_ifc_parser.get_elements_by_type("IfcProject")[0]
        assert project.global_id is not None
        assert len(project.global_id) > 0

    def test_project_has_name(self, parsed_ifc_parser: IfcGraphParser):
        project = parsed_ifc_parser.get_elements_by_type("IfcProject")[0]
        assert project.name is not None
        assert "Default Project" in project.name

    def test_wall_has_global_id_property(self, parsed_ifc_parser: IfcGraphParser):
        wall = parsed_ifc_parser.get_elements_by_type("IfcWall")[0]
        assert wall.properties[("Attributes", "GlobalId")] == wall.global_id

    def test_wall_has_name_property(self, parsed_ifc_parser: IfcGraphParser):
        wall = parsed_ifc_parser.get_elements_by_type("IfcWall")[0]
        assert "Wall" in wall.properties[("Attributes", "Name")]

    def test_pset_values_keep_their_pset(self, parsed_ifc_parser: IfcGraphParser):
        """The guideline tells values apart by pset as well as by name."""
        wall = parsed_ifc_parser.get_elements_by_type("IfcWall")[0]
        assert ("Pset_WallCommon", "IsExternal") in wall.properties

    def test_window_has_name(self, parsed_ifc_parser: IfcGraphParser):
        window = parsed_ifc_parser.get_elements_by_type("IfcWindow")[0]
        assert window.name is not None
        assert "Window" in window.name

    def test_get_element_by_global_id(self, parsed_ifc_parser: IfcGraphParser):
        """Look up a known GlobalId from the demo file."""
        # IfcProject GlobalId from the IFC file
        project_gid = "28hypXUBvBefc20SI8kfA$"
        node = parsed_ifc_parser.get_element_by_global_id(project_gid)
        assert node is not None
        assert node.ifc_type == "IfcProject"

    def test_get_element_by_unknown_global_id_returns_none(self, parsed_ifc_parser: IfcGraphParser):
        result = parsed_ifc_parser.get_element_by_global_id("NONEXISTENT_ID")
        assert result is None


# ===========================================================================
# Graph structural consistency
# ===========================================================================

class TestGraphConsistency:
    """Edge source/target references must point to existing nodes."""

    def test_edge_targets_reference_existing_nodes(self, parsed_ifc_parser: IfcGraphParser):
        all_node_ids = set(parsed_ifc_parser.nodes.keys())
        for node in parsed_ifc_parser.nodes.values():
            for edge in node.edges:
                assert edge.child_id in all_node_ids, (
                    f"Edge from {node.id} points to non-existent node {edge.child_id}"
                )

    def test_parent_ids_reference_existing_nodes(self, parsed_ifc_parser: IfcGraphParser):
        all_node_ids = set(parsed_ifc_parser.nodes.keys())
        for node in parsed_ifc_parser.nodes.values():
            if node.parent_id is not None:
                assert node.parent_id in all_node_ids, (
                    f"Node {node.id} has parent_id {node.parent_id} that doesn't exist."
                )

    def test_no_duplicate_global_ids(self, parsed_ifc_parser: IfcGraphParser):
        """Each GlobalId should map to exactly one node."""
        global_ids = [n.global_id for n in parsed_ifc_parser.nodes.values()]
        assert len(global_ids) == len(set(global_ids)), "Duplicate GlobalIds found."

    def test_no_self_referencing_edges(self, parsed_ifc_parser: IfcGraphParser):
        for node in parsed_ifc_parser.nodes.values():
            for edge in node.edges:
                assert edge.child_id != node.id, (
                    f"Node {node.id} has a self-referencing edge."
                )


# ===========================================================================
# Statistics and helper methods
# ===========================================================================

class TestStatisticsAndHelpers:

    def test_get_statistics_keys(self, parsed_ifc_parser: IfcGraphParser):
        stats = parsed_ifc_parser.get_statistics()
        assert "total_elements" in stats
        assert "unique_types" in stats
        assert "type_counts" in stats
        assert "hierarchy_depth" in stats
        assert "schema" in stats

    def test_total_elements_matches_nodes_count(self, parsed_ifc_parser: IfcGraphParser):
        stats = parsed_ifc_parser.get_statistics()
        assert stats["total_elements"] == len(parsed_ifc_parser.nodes)

    def test_hierarchy_depth_is_positive(self, parsed_ifc_parser: IfcGraphParser):
        depth = parsed_ifc_parser.get_hierarchy_depth()
        assert depth > 0, "Hierarchy depth must be positive for a valid IFC file."

    def test_hierarchy_depth_at_least_four(self, parsed_ifc_parser: IfcGraphParser):
        """Project -> Site -> Building -> Storey = depth 4 minimum."""
        depth = parsed_ifc_parser.get_hierarchy_depth()
        assert depth >= 4, f"Expected hierarchy depth >= 4, got {depth}."

    def test_schema_name(self, parsed_ifc_parser: IfcGraphParser):
        assert parsed_ifc_parser.schema_name == "IFC4"

    def test_get_all_element_types_returns_set(self, parsed_ifc_parser: IfcGraphParser):
        types = parsed_ifc_parser.get_all_element_types()
        assert isinstance(types, set)
        assert len(types) >= 7  # At least the 7 types we expect


# ===========================================================================
# Normalize deprecated types
# ===========================================================================

class TestNormalizeIfcType:

    def test_deprecated_wall_standard_case(self):
        result = IfcGraphParser._normalize_ifc_type("IfcWallStandardCase")
        assert result == "IfcWall"

    def test_non_deprecated_type_unchanged(self):
        result = IfcGraphParser._normalize_ifc_type("IfcWindow")
        assert result == "IfcWindow"

    def test_unknown_type_unchanged(self):
        result = IfcGraphParser._normalize_ifc_type("IfcCustomElement")
        assert result == "IfcCustomElement"


# ===========================================================================
# Error handling
# ===========================================================================

class TestErrorHandling:

    def test_invalid_file_path_raises(self):
        with pytest.raises(Exception):
            IfcGraphParser("/nonexistent/path/to/file.ifc")

    @pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")
    def test_non_ifc_file_raises(self, tmp_path):
        bad_file = tmp_path / "bad.ifc"
        bad_file.write_text("This is not an IFC file")
        with pytest.raises(Exception):
            IfcGraphParser(str(bad_file))


# ===========================================================================
# IfcEdge / IfcNode dataclass tests
# ===========================================================================

class TestIfcEdgeDataclass:

    def test_edge_creation(self):
        edge = IfcEdge(child_id="child-1", predicate="hasPart")
        assert edge.child_id == "child-1"
        assert edge.predicate == "hasPart"

    def test_edge_equality(self):
        e1 = IfcEdge(child_id="c1", predicate="rel")
        e2 = IfcEdge(child_id="c1", predicate="rel")
        assert e1 == e2

    def test_edge_inequality(self):
        e1 = IfcEdge(child_id="c1", predicate="rel")
        e2 = IfcEdge(child_id="c2", predicate="rel")
        assert e1 != e2


class TestIfcNodeDataclass:

    def test_node_creation_minimal(self):
        node = IfcNode(id="n1", global_id="g1", ifc_type="IfcWall", name=None)
        assert node.id == "n1"
        assert node.global_id == "g1"
        assert node.ifc_type == "IfcWall"
        assert node.name is None
        assert node.properties == {}
        assert node.edges == []
        assert node.parent_id is None

    def test_node_creation_full(self):
        edge = IfcEdge(child_id="c1", predicate="hasPart")
        node = IfcNode(
            id="n1",
            global_id="g1",
            ifc_type="IfcWall",
            name="Wall",
            properties={"GlobalId": "g1"},
            edges=[edge],
            parent_id="p1",
        )
        assert node.name == "Wall"
        assert len(node.edges) == 1
        assert node.parent_id == "p1"

    def test_add_edge_if_missing_adds_new_edge(self):
        node = IfcNode(id="n1", global_id="g1", ifc_type="IfcWall", name=None)
        IfcGraphParser._add_edge_if_missing(node, "c1", "hasPart")
        assert len(node.edges) == 1
        assert node.edges[0].child_id == "c1"

    def test_add_edge_if_missing_does_not_duplicate(self):
        node = IfcNode(id="n1", global_id="g1", ifc_type="IfcWall", name=None)
        IfcGraphParser._add_edge_if_missing(node, "c1", "hasPart")
        IfcGraphParser._add_edge_if_missing(node, "c1", "hasPart")
        assert len(node.edges) == 1

    def test_add_edge_if_missing_different_predicate(self):
        node = IfcNode(id="n1", global_id="g1", ifc_type="IfcWall", name=None)
        IfcGraphParser._add_edge_if_missing(node, "c1", "hasPart")
        IfcGraphParser._add_edge_if_missing(node, "c1", "isPartOf")
        assert len(node.edges) == 2


# ===========================================================================
# GraphDataModel conversion
# ===========================================================================

class TestToGraphDataModel:
    """What leaves the parser is a message another service has to upsert from."""

    IFC_CLASS = "https://identifier.buildingsmart.org/uri/buildingsmart/ifc/4.3/class/"

    def test_carries_the_use_case_it_was_given(self, parsed_ifc_parser: IfcGraphParser, ifc_ontology, ifc_guidelines):
        model = parsed_ifc_parser.to_graph_data_model(usecase_id="uc-1", ontology=ifc_ontology, guidelines=ifc_guidelines)

        assert model.useCaseId == "uc-1"

    def test_rejects_a_missing_use_case(self, parsed_ifc_parser: IfcGraphParser, ifc_ontology, ifc_guidelines):
        """The use case is part of every node's identity, so there is nothing
        sensible to fall back to."""
        with pytest.raises(ValueError, match="use case id is required"):
            parsed_ifc_parser.to_graph_data_model(usecase_id="", ontology=ifc_ontology, guidelines=ifc_guidelines)

    def test_one_node_per_parsed_element(self, parsed_ifc_parser: IfcGraphParser, ifc_ontology, ifc_guidelines):
        model = parsed_ifc_parser.to_graph_data_model(usecase_id="uc-1", ontology=ifc_ontology, guidelines=ifc_guidelines)

        assert len(model.nodes) == len(parsed_ifc_parser.nodes)

    def test_nodes_are_identified_by_their_ifc_global_id(
        self, parsed_ifc_parser: IfcGraphParser, ifc_ontology, ifc_guidelines
    ):
        """The GlobalId is the one value that survives a re-export from the
        authoring tool, which is what makes a second upload an update rather
        than a parallel copy of the whole building."""
        model = parsed_ifc_parser.to_graph_data_model(usecase_id="uc-1", ontology=ifc_ontology, guidelines=ifc_guidelines)

        global_ids = {node.global_id for node in parsed_ifc_parser.nodes.values()}

        assert {node.id for node in model.nodes} == global_ids

    def test_every_node_names_a_classification(self, parsed_ifc_parser: IfcGraphParser, ifc_ontology, ifc_guidelines):
        model = parsed_ifc_parser.to_graph_data_model(usecase_id="uc-1", ontology=ifc_ontology, guidelines=ifc_guidelines)

        for node in model.nodes:
            assert node.classificationIdentifier.startswith(self.IFC_CLASS)

    def test_properties_are_keyed_by_identifier_not_by_name(
        self, parsed_ifc_parser: IfcGraphParser, ifc_ontology, ifc_guidelines
    ):
        """Names are neither unique across classifications nor stable."""
        model = parsed_ifc_parser.to_graph_data_model(usecase_id="uc-1", ontology=ifc_ontology, guidelines=ifc_guidelines)

        keys = [key for node in model.nodes for key in node.properties]

        assert keys, "the demo model should carry some properties"
        assert all(key.startswith("https://") for key in keys)

    def test_a_name_property_keeps_its_name_segment(
        self, parsed_ifc_parser: IfcGraphParser, ifc_ontology, ifc_guidelines
    ):
        """The platform names an instance after a property whose identifier ends
        in /Name, so the segment has to survive the mapping."""
        model = parsed_ifc_parser.to_graph_data_model(usecase_id="uc-1", ontology=ifc_ontology, guidelines=ifc_guidelines)

        named = [
            node for node in model.nodes
            if any(key.rsplit("/", 1)[-1] == "Name" for key in node.properties)
        ]

        assert named, "at least one parsed element should carry a Name"

    def test_both_ends_of_every_relation_are_nodes_of_the_message(
        self, parsed_ifc_parser: IfcGraphParser, ifc_ontology, ifc_guidelines
    ):
        """A receiver resolves a relation only against the nodes it was sent and
        silently drops the rest."""
        model = parsed_ifc_parser.to_graph_data_model(usecase_id="uc-1", ontology=ifc_ontology, guidelines=ifc_guidelines)

        identities = {(node.classificationIdentifier, node.id) for node in model.nodes}

        assert model.relations, "the demo model should contain relations"
        for relation in model.relations:
            assert (relation.subject.classificationIdentifier, relation.subject.id) in identities
            assert (relation.object.classificationIdentifier, relation.object.id) in identities

    def test_relations_name_the_ontology_property_by_uri(
        self, parsed_ifc_parser: IfcGraphParser, ifc_ontology, ifc_guidelines
    ):
        """Each edge is named after the ontology property that allows its two
        classes, not after one name for everything."""
        model = parsed_ifc_parser.to_graph_data_model(usecase_id="uc-1", ontology=ifc_ontology, guidelines=ifc_guidelines)

        by_pair = {
            (relation.subject.classificationIdentifier.rsplit("/", 1)[-1],
             relation.object.classificationIdentifier.rsplit("/", 1)[-1]): relation.propertyUri
            for relation in model.relations
        }

        gaeco = "https://gaeco.ekkodale.com/ontology/"
        assert by_pair[("IfcProject", "IfcSite")] == f"{gaeco}aggregates"
        assert by_pair[("IfcBuildingStorey", "IfcWall")] == f"{gaeco}containsElement"
        assert by_pair[("IfcWall", "IfcOpeningElement")] == f"{gaeco}hasFillingElement"
        assert by_pair[("IfcOpeningElement", "IfcWindow")] == f"{gaeco}hasFillingElement"

    def test_relations_run_from_the_relating_end_under_the_most_specific_property(
        self, parsed_ifc_parser: IfcGraphParser, ifc_guidelines
    ):
        """An explicit property beats the generic one; a property of another IFC
        relationship is no candidate, however narrow."""
        gaeco = "https://gaeco.ekkodale.com/ontology/"
        ifc_class = f"{IFC}class/"
        relations = OntologyRelations()
        relations.put("ifc", read_object_properties(IFC_RELATIONS))
        relations.put("explicit", read_object_properties([
            {"Subjects": [f"{ifc_class}IfcBuildingStorey"],
             "PropertyUri": "https://example.org/storeyHasWall",
             "Objects": [f"{ifc_class}IfcWall"]},
            {"Subjects": [f"{ifc_class}IfcBuildingStorey"],
             "PropertyUri": f"{gaeco}hasSpaceBoundaryElement",
             "Objects": [f"{ifc_class}IfcWindow"]},
        ]))

        model = parsed_ifc_parser.to_graph_data_model(usecase_id="uc-1", ontology=relations, guidelines=ifc_guidelines)

        found = {
            (relation.subject.classificationIdentifier.rsplit("/", 1)[-1],
             relation.propertyUri.rsplit("/", 1)[-1],
             relation.object.classificationIdentifier.rsplit("/", 1)[-1])
            for relation in model.relations
        }
        assert found == {
            ("IfcProject", "aggregates", "IfcSite"),
            ("IfcSite", "aggregates", "IfcBuilding"),
            ("IfcBuilding", "aggregates", "IfcBuildingStorey"),
            ("IfcBuildingStorey", "storeyHasWall", "IfcWall"),
            ("IfcBuildingStorey", "containsElement", "IfcWindow"),
            ("IfcWall", "hasFillingElement", "IfcOpeningElement"),
            ("IfcOpeningElement", "hasFillingElement", "IfcWindow"),
        }

    def test_leaves_out_an_edge_no_ontology_allows(
        self, parsed_ifc_parser: IfcGraphParser, ifc_guidelines
    ):
        """Sent under a made-up name it would be a relation no ontology defines."""
        relations = OntologyRelations()
        relations.put("aggregates-only", [
            prop for prop in read_object_properties(IFC_RELATIONS)
            if prop.uri.endswith("/aggregates")
        ])

        model = parsed_ifc_parser.to_graph_data_model(usecase_id="uc-1", ontology=relations, guidelines=ifc_guidelines)

        assert {relation.propertyUri.rsplit("/", 1)[-1] for relation in model.relations} == {
            "aggregates"
        }
        assert {
            (unresolved.ifc_relation, unresolved.object_class.rsplit("/", 1)[-1])
            for unresolved in parsed_ifc_parser.unresolved_relations
        } == {
            ("IfcRelContainedInSpatialStructure", "IfcWall"),
            ("IfcRelContainedInSpatialStructure", "IfcWindow"),
            ("IfcRelVoidsElement", "IfcOpeningElement"),
            ("IfcRelFillsElement", "IfcWindow"),
        }

    def test_relation_count_matches_the_parsed_edges(
        self, parsed_ifc_parser: IfcGraphParser, ifc_ontology, ifc_guidelines
    ):
        model = parsed_ifc_parser.to_graph_data_model(usecase_id="uc-1", ontology=ifc_ontology, guidelines=ifc_guidelines)

        edges = sum(len(node.edges) for node in parsed_ifc_parser.nodes.values())

        assert len(model.relations) == edges

    def test_values_are_keyed_by_the_guidelines_property_identifier(
        self, parsed_ifc_parser: IfcGraphParser, ifc_ontology, ifc_guidelines
    ):
        """The key access rights and stored values are kept by."""
        model = parsed_ifc_parser.to_graph_data_model(usecase_id="uc-1", ontology=ifc_ontology, guidelines=ifc_guidelines)

        wall = next(node for node in model.nodes if node.classificationIdentifier.endswith("/IfcWall"))

        assert set(wall.properties) == {
            f"{IFC}prop/GlobalId", f"{IFC}prop/Name", f"{IFC}prop/Description",
            f"{IFC}prop/IsExternal", f"{IFC}prop/LoadBearing",
        }

    def test_leaves_out_a_value_the_guideline_does_not_have(
        self, parsed_ifc_parser: IfcGraphParser, ifc_ontology, ifc_guidelines
    ):
        """Sent under a made-up identifier it would be a property no guideline,
        and so no access right, knows."""
        parsed_ifc_parser.to_graph_data_model(usecase_id="uc-1", ontology=ifc_ontology, guidelines=ifc_guidelines)

        unresolved = set(parsed_ifc_parser.unresolved_properties)

        assert ("IfcWall", "Pset_WallCommon", "Reference") in unresolved
        assert ("IfcWindow", "Pset_WindowCommon", "IsExternal") in unresolved
        assert not any(name in ("IsExternal", "LoadBearing") for ifc_type, _, name in unresolved
                       if ifc_type == "IfcWall")

    def test_leaves_out_an_element_the_guideline_does_not_classify(
        self, parsed_ifc_parser: IfcGraphParser, ifc_ontology, ifc_guidelines
    ):
        """And every edge to or from it - a relation needs both ends."""
        ifc_guidelines.remove_classification("ifc", f"{IFC}class/IfcOpeningElement")

        model = parsed_ifc_parser.to_graph_data_model(usecase_id="uc-1", ontology=ifc_ontology, guidelines=ifc_guidelines)

        assert parsed_ifc_parser.unclassified == ["IfcOpeningElement"]
        assert not any(node.classificationIdentifier.endswith("/IfcOpeningElement") for node in model.nodes)
        assert not any(
            end.classificationIdentifier.endswith("/IfcOpeningElement")
            for relation in model.relations for end in (relation.subject, relation.object)
        )
        assert parsed_ifc_parser.unresolved_relations == []

    def test_parsing_the_same_file_twice_yields_the_same_properties(
        self, sample_ifc_path: str, ifc_ontology, ifc_guidelines
    ):
        first = IfcGraphParser(sample_ifc_path).to_graph_data_model(usecase_id="uc-1", ontology=ifc_ontology, guidelines=ifc_guidelines)
        second = IfcGraphParser(sample_ifc_path).to_graph_data_model(usecase_id="uc-1", ontology=ifc_ontology, guidelines=ifc_guidelines)

        keys_of = lambda model: {(n.id, key) for n in model.nodes for key in n.properties}

        assert keys_of(first) == keys_of(second)

    def test_parsing_the_same_file_twice_yields_the_same_identities(
        self, sample_ifc_path: str, ifc_ontology, ifc_guidelines
    ):
        """Without this a re-upload would duplicate the whole building."""
        first = IfcGraphParser(sample_ifc_path).to_graph_data_model(usecase_id="uc-1", ontology=ifc_ontology, guidelines=ifc_guidelines)
        second = IfcGraphParser(sample_ifc_path).to_graph_data_model(usecase_id="uc-1", ontology=ifc_ontology, guidelines=ifc_guidelines)

        assert {n.id for n in first.nodes} == {n.id for n in second.nodes}
