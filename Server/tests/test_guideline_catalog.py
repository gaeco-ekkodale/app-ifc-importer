# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""Tests for classifying IFC elements and keying their values by the guideline.

The guideline says what an element is an instance of and what its values are
called. What matters is that a classification is read the way the Guideline
Service publishes it, that a value is told apart by its pset, and that an
upserted, deleted or re-coded classification - or a deleted guideline - leaves
exactly the classes it should.
"""
from src.guideline_catalog import Guidelines, read_classification
from tests.conftest import IFC, IFC_CLASSIFICATIONS, classification


def ibpdi_building(**overrides) -> dict:
    """A classification of the IBPDI guideline, which fills in ``Code`` throughout."""
    return {
        "Identifier": "https://ibpdi.org/ontology/2.0/Building",
        "Code": "Building",
        "Properties": [{
            "Identifier": "https://ibpdi.org/ontology/2.0/Building/Kind",
            "PropertySet": {"Name": "General"},
            "Property": {"Identifier": "https://ibpdi.org/ontology/2.0/Building/Kind", "Code": "Type"},
        }],
        **overrides,
    }


class TestReadClassification:
    """read_classification()"""

    def test_reads_the_code_the_identifier_and_the_properties(self):
        code, wall = read_classification(IFC_CLASSIFICATIONS[4])

        assert code == "IfcWall"
        assert wall.identifier == f"{IFC}class/IfcWall"
        assert wall.property_for("Pset_WallCommon", "IsExternal") == f"{IFC}prop/IsExternal"
        assert len(wall.properties) == 5

    def test_ignores_a_classification_the_domain_does_not_list(self):
        """Only reachable as a parent or child; no gaeco service projects it."""
        assert read_classification({**IFC_CLASSIFICATIONS[4], "ReferencedOnly": True}) is None

    def test_tells_values_apart_by_their_pset(self):
        """IFC reuses property names across psets."""
        _, wall = read_classification(classification(
            "IfcWall", [("Attributes", "Status"), ("Pset_WallCommon", "IsExternal")],
        ))

        assert wall.property_for("Attributes", "Status") == f"{IFC}prop/Status"
        assert wall.property_for("Pset_WallCommon", "Status") is None
        assert wall.property_for("Attributes", "IsExternal") is None

    def test_prefers_a_code_over_the_identifiers_last_segment(self):
        """The IBPDI guideline fills in Code; the IFC one leaves it out."""
        _, building = read_classification(ibpdi_building())

        assert building.property_for("General", "Type") == "https://ibpdi.org/ontology/2.0/Building/Kind"
        assert building.property_for("General", "Kind") is None

    def test_publishes_a_value_under_the_assigned_propertys_identifier(self):
        """It is what stored values and access rights are keyed by, and differs
        from the classification property's own when several share a property."""
        content = classification("IfcWall", [("Attributes", "Name")])
        content["Properties"][0]["Identifier"] = f"{IFC}class/IfcWall/Name"

        _, wall = read_classification(content)

        assert wall.property_for("Attributes", "Name") == f"{IFC}prop/Name"

    def test_falls_back_to_the_classification_propertys_identifier(self):
        content = classification("IfcWall", [("Attributes", "Name")])
        del content["Properties"][0]["Property"]

        _, wall = read_classification(content)

        assert wall.property_for("Attributes", "Name") == f"{IFC}prop/Name"

    def test_keeps_the_first_of_a_property_listed_twice(self):
        """The IFC guideline has such duplicates."""
        content = classification("IfcWall", [("Attributes", "Name"), ("Attributes", "Name")])
        content["Properties"][1]["Property"]["Identifier"] = f"{IFC}prop/Other/Name"

        _, wall = read_classification(content)

        assert wall.property_for("Attributes", "Name") == f"{IFC}prop/Name"

    def test_files_a_property_without_a_property_set_under_an_empty_name(self):
        content = classification("IfcWall", [("Attributes", "Name")])
        del content["Properties"][0]["PropertySet"]

        _, wall = read_classification(content)

        assert wall.property_for("", "Name") == f"{IFC}prop/Name"

    def test_reads_a_classification_without_properties(self):
        """Absent values are left out of the JSON, an empty list among them."""
        code, cls = read_classification({"Identifier": "id", "Code": "IfcSpace"})

        assert (code, cls.identifier, dict(cls.properties)) == ("IfcSpace", "id", {})

    def test_cannot_classify_anything_without_a_code_or_an_identifier(self):
        assert read_classification(ibpdi_building(Code=None)) is None
        assert read_classification(ibpdi_building(Identifier="")) is None


class TestGuidelines:
    """Guidelines"""

    def test_an_upserted_classification_classifies_by_its_code(self):
        guidelines = Guidelines()

        guidelines.upsert_classification("g", classification("IfcWall", []))

        assert guidelines.class_for("IfcWall").identifier == f"{IFC}class/IfcWall"
        assert not guidelines.is_empty

    def test_an_upsert_replaces_the_classification_as_a_whole(self):
        """The event carries the complete state, so a property no longer listed is gone."""
        guidelines = Guidelines()
        guidelines.upsert_classification("g", classification(
            "IfcWall", [("Attributes", "Name"), ("Pset_WallCommon", "IsExternal")],
        ))

        guidelines.upsert_classification("g", classification("IfcWall", [("Attributes", "Name")]))

        wall = guidelines.class_for("IfcWall")
        assert wall.property_for("Attributes", "Name") == f"{IFC}prop/Name"
        assert wall.property_for("Pset_WallCommon", "IsExternal") is None

    def test_a_classification_whose_code_changed_no_longer_classifies_by_the_old_one(self):
        guidelines = Guidelines()
        guidelines.upsert_classification("g", classification("IfcWall", []))

        renamed = classification("IfcWall", [])
        renamed["Code"] = "IfcWallStandardCase"
        guidelines.upsert_classification("g", renamed)

        assert guidelines.class_for("IfcWall") is None
        assert guidelines.class_for("IfcWallStandardCase").identifier == f"{IFC}class/IfcWall"

    def test_a_classification_that_lost_its_code_classifies_nothing_any_more(self):
        guidelines = Guidelines()
        guidelines.upsert_classification("g", classification("IfcWall", []))

        coded_out = classification("IfcWall", [])
        del coded_out["Code"]

        assert guidelines.upsert_classification("g", coded_out) is None
        assert guidelines.class_for("IfcWall") is None
        assert guidelines.is_empty

    def test_a_deleted_classification_is_gone(self):
        guidelines = Guidelines()
        guidelines.upsert_classification("g", classification("IfcWall", []))
        guidelines.upsert_classification("g", classification("IfcSlab", []))

        assert guidelines.remove_classification("g", f"{IFC}class/IfcWall") is True

        assert guidelines.class_for("IfcWall") is None
        assert guidelines.class_for("IfcSlab") is not None

    def test_deleting_an_unknown_classification_says_so(self):
        guidelines = Guidelines()
        guidelines.upsert_classification("g", classification("IfcWall", []))

        assert guidelines.remove_classification("g", f"{IFC}class/IfcSlab") is False
        assert guidelines.remove_classification("other", f"{IFC}class/IfcWall") is False
        assert guidelines.class_for("IfcWall") is not None

    def test_a_classification_is_only_deleted_from_its_own_guideline(self):
        """Identifiers are unique within a guideline, not across guidelines."""
        guidelines = Guidelines()
        guidelines.upsert_classification("old", classification("IfcWall", []))
        guidelines.upsert_classification("new", classification("IfcWall", []))

        guidelines.remove_classification("new", f"{IFC}class/IfcWall")

        assert guidelines.class_for("IfcWall") is not None

    def test_deleting_the_classification_a_shared_code_resolves_to_hands_it_to_the_other(self):
        """Two classifications of one guideline with one code: without the
        other one taking over, the code would be unknown although it is defined."""
        guidelines = Guidelines()
        guidelines.upsert_classification("g", {"Identifier": "first", "Code": "IfcWall"})
        guidelines.upsert_classification("g", {"Identifier": "second", "Code": "IfcWall"})

        assert guidelines.class_for("IfcWall").identifier == "second"

        guidelines.remove_classification("g", "second")

        assert guidelines.class_for("IfcWall").identifier == "first"

    def test_a_code_in_two_guidelines_resolves_to_the_one_upserted_last(self):
        guidelines = Guidelines()
        guidelines.upsert_guideline("old")
        guidelines.upsert_classification("old", {"Identifier": "old-wall", "Code": "IfcWall"})
        guidelines.upsert_guideline("new")
        guidelines.upsert_classification("new", {"Identifier": "new-wall", "Code": "IfcWall"})

        assert guidelines.class_for("IfcWall").identifier == "new-wall"

        guidelines.upsert_guideline("old")

        assert guidelines.class_for("IfcWall").identifier == "old-wall"

    def test_a_changed_classification_does_not_make_its_guideline_win(self):
        """Only a GuidelineUpserted does. An upload over the old guideline sends
        just its changed classifications, which must not take over from a newer
        guideline."""
        guidelines = Guidelines()
        guidelines.upsert_guideline("old")
        guidelines.upsert_classification("old", {"Identifier": "old-wall", "Code": "IfcWall"})
        guidelines.upsert_guideline("new")
        guidelines.upsert_classification("new", {"Identifier": "new-wall", "Code": "IfcWall"})

        guidelines.upsert_classification("old", {"Identifier": "old-wall", "Code": "IfcWall", "Name": "v2"})

        assert guidelines.class_for("IfcWall").identifier == "new-wall"

    def test_a_deleted_guideline_takes_its_classes_with_it(self):
        guidelines = Guidelines()
        guidelines.upsert_guideline("g")
        guidelines.upsert_classification("g", classification("IfcWall", []))

        assert guidelines.remove_guideline("g") is True

        assert guidelines.class_for("IfcWall") is None
        assert guidelines.is_empty
        assert guidelines.remove_guideline("g") is False

    def test_is_empty_while_no_guideline_has_a_class(self):
        guidelines = Guidelines()
        assert guidelines.is_empty

        guidelines.upsert_guideline("g")
        assert guidelines.is_empty

    def test_is_not_caught_up_until_told(self):
        """Its consumer knows when the replay at startup is through; a filled
        catalog does not."""
        guidelines = Guidelines()
        guidelines.upsert_classification("g", classification("IfcWall", []))

        assert not guidelines.is_caught_up

        guidelines.mark_caught_up()

        assert guidelines.is_caught_up

    def test_counts_its_guidelines_and_classes(self):
        guidelines = Guidelines()
        guidelines.upsert_guideline("empty")

        for content in IFC_CLASSIFICATIONS:
            guidelines.upsert_classification("ifc", content)

        assert guidelines.counts() == (2, len(IFC_CLASSIFICATIONS))
