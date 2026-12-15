# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""Tests for choosing a relation's property from the consumed ontologies.

The importer publishes an edge under the object property that allows its two
classes, and leaves it out when none does. What matters is that the choice is
the one the ontology intends, that it is the same on every run, and that an
ontology that is replaced or deleted takes its properties with it.
"""
import pytest

from src.ontology_relations import ObjectProperty, OntologyRelations, read_object_properties, read_superclasses

EX = "https://example.org/"
GAECO = "https://gaeco.ekkodale.com/ontology/"


def content(name, subjects=(), objects=()):
    """An ``OntologyRelationContent`` as published."""
    return {
        "Subjects": [f"{EX}{s}" for s in subjects],
        "PropertyUri": f"{EX}{name}" if name else "",
        "Objects": [f"{EX}{o}" for o in objects],
    }


RELATIONS = [
    content("aggregates", ["Storey"], ["Space"]),
    content("containsElement", ["Storey", "Space"], ["Space", "Wall", "Door"]),
    content("withoutObjects", ["Storey"], []),
    content("withoutSubjects", [], ["Wall"]),
    content("", ["Storey"], ["Wall"]),
]


def prop(name, domains, ranges):
    return ObjectProperty(f"{EX}{name}", frozenset(f"{EX}{d}" for d in domains),
                          frozenset(f"{EX}{r}" for r in ranges))


class TestReadObjectProperties:
    """read_object_properties()"""

    def test_reads_subjects_as_domains_and_objects_as_ranges(self):
        properties = {p.uri: p for p in read_object_properties(RELATIONS)}

        contains = properties[f"{EX}containsElement"]
        assert contains.domains == {f"{EX}Storey", f"{EX}Space"}
        assert contains.ranges == {f"{EX}Space", f"{EX}Wall", f"{EX}Door"}

    def test_keeps_only_relations_that_connect_two_classes(self):
        """One without a property, a subject or an object names no edge."""
        uris = {p.uri for p in read_object_properties(RELATIONS)}

        assert uris == {f"{EX}aggregates", f"{EX}containsElement"}

    def test_keeps_relations_of_one_property_apart(self):
        """Together they allow the pairs of each entry and no others."""
        relations = OntologyRelations()
        relations.put("o-1", read_object_properties([
            content("connects", ["A"], ["X"]),
            content("connects", ["B"], ["Y"]),
        ]))

        assert relations.property_for(f"{EX}A", f"{EX}X") == f"{EX}connects"
        assert relations.property_for(f"{EX}B", f"{EX}Y") == f"{EX}connects"
        assert relations.property_for(f"{EX}A", f"{EX}Y") is None
        assert relations.property_for(f"{EX}B", f"{EX}X") is None

    @pytest.mark.parametrize("relations", [
        [f"{EX}aggregates"],
        [{"Subjects": f"{EX}Storey", "PropertyUri": f"{EX}aggregates", "Objects": [f"{EX}Space"]}],
        [{"Subjects": [f"{EX}Storey"], "PropertyUri": f"{EX}aggregates",
          "Objects": [{"Uri": f"{EX}Space"}]}],
    ], ids=["relation no object", "subjects no list", "object no IRI"])
    def test_raises_for_a_relation_of_the_wrong_shape(self, relations):
        with pytest.raises((AttributeError, TypeError)):
            read_object_properties(relations)


class TestPropertyFor:
    """OntologyRelations.property_for()"""

    @pytest.fixture
    def relations(self):
        relations = OntologyRelations()
        relations.put("o-1", read_object_properties(RELATIONS))
        return relations

    def test_finds_the_property_that_allows_the_pair(self, relations):
        assert relations.property_for(f"{EX}Space", f"{EX}Wall") == f"{EX}containsElement"

    def test_is_none_for_a_pair_no_ontology_allows(self, relations):
        assert relations.property_for(f"{EX}Wall", f"{EX}Storey") is None

    def test_does_not_read_the_pair_backwards(self, relations):
        assert relations.property_for(f"{EX}Space", f"{EX}Storey") is None

    def test_prefers_the_narrower_of_two_properties(self, relations):
        """A storey both aggregates and contains a space. The property allowed
        between fewer classes says more about the pair."""
        assert relations.property_for(f"{EX}Storey", f"{EX}Space") == f"{EX}aggregates"

    def test_breaks_a_tie_by_uri(self):
        """The same on every instance and after every restart."""
        relations = OntologyRelations()
        relations.put("o-1", [prop("zeta", ["A"], ["B"])])
        relations.put("o-2", [prop("alpha", ["A"], ["B"])])

        assert relations.property_for(f"{EX}A", f"{EX}B") == f"{EX}alpha"

    def test_draws_on_every_ontology(self):
        relations = OntologyRelations()
        relations.put("o-1", [prop("first", ["A"], ["B"])])
        relations.put("o-2", [prop("second", ["B"], ["C"])])

        assert relations.property_for(f"{EX}A", f"{EX}B") == f"{EX}first"
        assert relations.property_for(f"{EX}B", f"{EX}C") == f"{EX}second"

    def test_a_replaced_ontology_takes_its_old_properties_with_it(self, relations):
        assert relations.property_for(f"{EX}Space", f"{EX}Wall") is not None

        relations.put("o-1", [prop("aggregates", ["Storey"], ["Space"])])

        assert relations.property_for(f"{EX}Space", f"{EX}Wall") is None

    def test_a_deleted_ontology_takes_its_properties_with_it(self, relations):
        assert relations.property_for(f"{EX}Storey", f"{EX}Space") is not None

        assert relations.remove("o-1") is True

        assert relations.property_for(f"{EX}Storey", f"{EX}Space") is None
        assert relations.is_empty

    def test_allows_a_property_for_subclasses_of_its_classes(self):
        """containsElement names IfcSpatialElement and IfcProduct, the edge a storey and a wall.
        The hierarchy may come from another ontology."""
        relations = OntologyRelations()
        relations.put("relations", [prop("containsElement", ["SpatialElement"], ["Product"])])
        relations.put("classes", [], read_superclasses([
            {"Uri": f"{EX}Storey", "SubClassOf": [f"{EX}SpatialElement"]},
            {"Uri": f"{EX}Wall", "SubClassOf": [f"{EX}Element"]},
            {"Uri": f"{EX}Element", "SubClassOf": [f"{EX}Product"]},
        ]))

        assert relations.property_for(f"{EX}Storey", f"{EX}Wall") == f"{EX}containsElement"
        assert relations.property_for(f"{EX}Wall", f"{EX}Storey") is None

    def test_prefers_the_property_that_names_the_classes_most_closely(self):
        """aggregates names storey and space themselves, containsElement only their superclasses."""
        relations = OntologyRelations()
        relations.put("o-1", [
            prop("aggregates", ["Storey", "Building", "Site"], ["Space", "Storey", "Building"]),
            prop("containsElement", ["SpatialElement"], ["Product"]),
        ], read_superclasses([
            {"Uri": f"{EX}Storey", "SubClassOf": [f"{EX}SpatialElement"]},
            {"Uri": f"{EX}Space", "SubClassOf": [f"{EX}SpatialElement"]},
            {"Uri": f"{EX}SpatialElement", "SubClassOf": [f"{EX}Product"]},
        ]))

        assert relations.property_for(f"{EX}Storey", f"{EX}Space") == f"{EX}aggregates"

    def test_is_empty_while_no_ontology_has_a_usable_property(self):
        relations = OntologyRelations()
        assert relations.is_empty

        relations.put("o-1", [])
        assert relations.is_empty

        relations.put("o-2", [prop("p", ["A"], ["B"])])
        assert not relations.is_empty


class TestPropertyForAnIfcRelationship:
    """OntologyRelations.property_for() with the IFC relationship an edge was read from."""

    @pytest.fixture
    def relations(self):
        """The generic properties of ifc4x3-gaeco-relations, cut down."""
        relations = OntologyRelations()
        relations.put("ifc", [
            ObjectProperty(f"{GAECO}aggregates", frozenset({f"{EX}Building", f"{EX}Storey"}),
                           frozenset({f"{EX}Storey", f"{EX}Space"})),
            ObjectProperty(f"{GAECO}containsElement", frozenset({f"{EX}SpatialElement"}),
                           frozenset({f"{EX}Product"})),
            ObjectProperty(f"{GAECO}hasSpaceBoundaryElement", frozenset({f"{EX}Space"}),
                           frozenset({f"{EX}Element"})),
            ObjectProperty(f"{GAECO}hasFillingElement", frozenset({f"{EX}Element"}),
                           frozenset({f"{EX}Element"})),
        ], read_superclasses([
            {"Uri": f"{EX}Building", "SubClassOf": [f"{EX}SpatialElement"]},
            {"Uri": f"{EX}Storey", "SubClassOf": [f"{EX}SpatialElement"]},
            {"Uri": f"{EX}Space", "SubClassOf": [f"{EX}SpatialElement"]},
            {"Uri": f"{EX}SpatialElement", "SubClassOf": [f"{EX}Product"]},
            {"Uri": f"{EX}Furniture", "SubClassOf": [f"{EX}Element"]},
            {"Uri": f"{EX}Stair", "SubClassOf": [f"{EX}Element"]},
            {"Uri": f"{EX}Member", "SubClassOf": [f"{EX}Element"]},
            {"Uri": f"{EX}Element", "SubClassOf": [f"{EX}Product"]},
        ]))
        return relations

    def test_leaves_out_a_property_of_another_ifc_relationship(self, relations):
        """A space contains its furniture; hasSpaceBoundaryElement names the pair
        more closely but stands for IfcRelSpaceBoundary."""
        assert relations.property_for(
            f"{EX}Space", f"{EX}Furniture", "IfcRelContainedInSpatialStructure"
        ) == f"{GAECO}containsElement"

    def test_is_none_when_only_properties_of_other_relationships_fit(self, relations):
        """The parts of a stair: aggregates names spatial classes only, and
        hasFillingElement stands for openings and their fillings."""
        assert relations.property_for(f"{EX}Stair", f"{EX}Member", "IfcRelAggregates") is None

    def test_one_property_may_stand_for_several_relationships(self, relations):
        for relationship in ("IfcRelVoidsElement", "IfcRelFillsElement"):
            assert relations.property_for(
                f"{EX}Stair", f"{EX}Member", relationship
            ) == f"{GAECO}hasFillingElement"

    def test_prefers_an_explicit_property_over_the_generic_one(self, relations):
        relations.put("explicit", [prop("buildingHasStorey", ["Building"], ["Storey"])])

        assert relations.property_for(
            f"{EX}Building", f"{EX}Storey", "IfcRelAggregates"
        ) == f"{EX}buildingHasStorey"
        assert relations.property_for(
            f"{EX}Storey", f"{EX}Space", "IfcRelAggregates"
        ) == f"{GAECO}aggregates"

    def test_prefers_an_explicit_property_that_names_the_classes_more_closely(self, relations):
        """Allowed for a superclass of the object only, it is still closer than
        containsElement."""
        relations.put("explicit", [prop("spaceHasElement", ["Space"], ["Element"])])

        assert relations.property_for(
            f"{EX}Space", f"{EX}Furniture", "IfcRelContainedInSpatialStructure"
        ) == f"{EX}spaceHasElement"

    def test_does_not_read_the_pair_backwards(self, relations):
        """The storey is the part, the building the whole."""
        assert relations.property_for(f"{EX}Storey", f"{EX}Building", "IfcRelAggregates") is None
