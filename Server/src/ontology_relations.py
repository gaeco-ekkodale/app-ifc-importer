# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

###############################################################################
# Ontology Relations
###############################################################################
"""Which ontology property connects two classes.

The relations the importer publishes are named after the ontologies the
platform consumes: an object property whose domain names the class of one end
and whose range names the class of the other is what the edge between them is
called.

The subject is the relating end of the IFC relationship (the whole, the spatial
structure, the voided element, the opening) and the object the related one; the
ontology has to allow the pair in that direction. A property allowed for a class
is allowed for its subclasses too: ``containsElement`` names ``IfcSpatialElement``
and ``IfcProduct`` and connects an ``IfcBuildingStorey`` with an ``IfcWall``. The
hierarchy is the ``SubClassOf`` of all consumed ontologies together.

The properties of the IFC relation ontology are each derived from IFC
relationships (:data:`IFC_RELATIONSHIPS`) and only name an edge read from one of
them: an ``IfcSpace`` contains its furniture, it is not bounded by it. Any other
property is an explicit one and names every edge its classes fit.

Of the properties left, the one naming the two classes most closely wins (the
fewest steps up the hierarchy), then the narrowest: a property allowed between
few classes says more about the pair than one allowed between many. So an
explicit property beats the generic one as soon as it is more specific.
"""
from collections import deque
from dataclasses import dataclass
import logging
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Tuple

_GAECO = "https://gaeco.ekkodale.com/ontology/"

#: The properties of the gaeco repository's ``ifc4x3-gaeco-relations`` with the IFC
#: relationships they are derived from, as their ``rdfs:comment`` says. The
#: ontology topic carries no comments.
IFC_RELATIONSHIPS: Mapping[str, FrozenSet[str]] = {
    f"{_GAECO}aggregates": frozenset({"IfcRelAggregates"}),
    f"{_GAECO}containsElement": frozenset({"IfcRelContainedInSpatialStructure"}),
    f"{_GAECO}declares": frozenset({"IfcRelDeclares"}),
    f"{_GAECO}hasAssignedElement": frozenset({"IfcRelAssignsToProduct"}),
    f"{_GAECO}hasFillingElement": frozenset({"IfcRelVoidsElement", "IfcRelFillsElement"}),
    f"{_GAECO}hasSpaceBoundaryElement": frozenset({"IfcRelSpaceBoundary"}),
    f"{_GAECO}hasWorkCalendarAssignment": frozenset({"IfcRelAssignsToControl"}),
    f"{_GAECO}isFollowedByTask": frozenset({"IfcRelSequence"}),
    f"{_GAECO}nestsTask": frozenset({"IfcRelNests"}),
}


@dataclass(frozen=True)
class ObjectProperty:
    """One ``owl:ObjectProperty`` with the classes it may connect.

    Attributes:
        uri: The property, as the full URI the relation is published under.
        domains: The classes the subject end may be.
        ranges: The classes the object end may be.
    """

    uri: str
    domains: FrozenSet[str]
    ranges: FrozenSet[str]

    @property
    def breadth(self) -> int:
        """How many class pairs the property allows - smaller is more specific."""
        return len(self.domains) * len(self.ranges)


def read_object_properties(relations: Iterable[Mapping[str, Any]]) -> List[ObjectProperty]:
    """The object properties the ``Relations`` of an ``OntologyUpserted`` describe.

    One per entry, ``Subjects`` as the domains and ``Objects`` as the ranges.
    Several entries with the same ``PropertyUri`` stay apart: together they
    allow the pairs of each entry, not every subject of one with every object of
    another. An entry without a property, a subject or an object is of no use
    for choosing an edge and is skipped.

    Raises:
        AttributeError, TypeError: An entry, or its subjects or objects, is not
            of the shape the contract gives it.
    """
    read = []

    for relation in relations:
        uri = relation.get("PropertyUri")
        subjects = _iris(relation.get("Subjects"))
        objects = _iris(relation.get("Objects"))

        if isinstance(uri, str) and uri and subjects and objects:
            read.append(ObjectProperty(uri, subjects, objects))

    return read


def read_superclasses(classes: Iterable[Mapping[str, Any]]) -> Dict[str, FrozenSet[str]]:
    """The direct superclasses per class in the ``Classes`` of an ``OntologyUpserted``.

    A class without ``Uri`` or without superclasses is left out.

    Raises:
        AttributeError, TypeError: An entry, or its superclasses, is not of the
            shape the contract gives it.
    """
    read = {}

    for ontology_class in classes:
        uri = ontology_class.get("Uri")
        parents = _iris(ontology_class.get("SubClassOf"))

        if isinstance(uri, str) and uri and parents:
            read[uri] = parents

    return read


def _iris(value: Any) -> FrozenSet[str]:
    """A list of IRIs as a set; an absent list is empty."""
    if value is None:
        return frozenset()

    if not isinstance(value, list) or not all(isinstance(iri, str) for iri in value):
        raise TypeError(f"expected a list of IRIs, got {value!r}")

    return frozenset(value)


class OntologyRelations:
    """The object properties of every ontology consumed so far.

    Kept per ontology so a replaced or deleted ontology takes exactly its own
    properties with it. All ontologies count at once: a use case does not name
    the ontologies it is governed by, so there is nothing to narrow them down
    by.

    Complete only once the consumer has replayed the topic up to where it stood
    at startup (:attr:`is_caught_up`).
    """

    def __init__(self, logger: Optional[logging.Logger] = None):
        self.logger = logger or logging.getLogger(__name__)
        self._by_ontology: Dict[str, List[ObjectProperty]] = {}
        self._superclasses_by_ontology: Dict[str, Dict[str, FrozenSet[str]]] = {}
        self._ancestors: Dict[str, Dict[str, int]] = {}
        self._resolved: Dict[Tuple[str, str, Optional[str]], Optional[str]] = {}
        self._caught_up = False

    @property
    def is_empty(self) -> bool:
        """Whether no ontology has contributed a single usable property yet."""
        return not any(self._by_ontology.values())

    @property
    def is_caught_up(self) -> bool:
        """Whether everything published before this service started has been read."""
        return self._caught_up

    def mark_caught_up(self) -> None:
        """Note that the replay at startup is complete. Stays so for the run."""
        self._caught_up = True

    def counts(self) -> Tuple[int, int]:
        """The number of ontologies, and of the object properties they contribute."""
        return (
            len(self._by_ontology),
            sum(len(properties) for properties in self._by_ontology.values()),
        )

    def put(
        self,
        ontology_id: str,
        properties: List[ObjectProperty],
        superclasses: Optional[Mapping[str, FrozenSet[str]]] = None,
    ) -> None:
        """Set the properties and class hierarchy of one ontology, replacing what it had before."""
        self._by_ontology[ontology_id] = list(properties)
        self._superclasses_by_ontology[ontology_id] = dict(superclasses or {})
        self._forget()

    def remove(self, ontology_id: str) -> bool:
        """Drop an ontology's properties and class hierarchy. Returns whether it was known."""
        removed = self._by_ontology.pop(ontology_id, None) is not None
        self._superclasses_by_ontology.pop(ontology_id, None)
        self._forget()
        return removed

    def _forget(self) -> None:
        self._ancestors.clear()
        self._resolved.clear()

    def _ancestors_of(self, iri: str) -> Dict[str, int]:
        """The class itself and all its superclasses, with the steps up to each."""
        if iri not in self._ancestors:
            steps = {iri: 0}
            queue = deque([iri])

            while queue:
                current = queue.popleft()
                for superclasses in self._superclasses_by_ontology.values():
                    for parent in superclasses.get(current, ()):
                        if parent not in steps:
                            steps[parent] = steps[current] + 1
                            queue.append(parent)

            self._ancestors[iri] = steps

        return self._ancestors[iri]

    def property_for(
        self, subject_class: str, object_class: str, ifc_relationship: Optional[str] = None
    ) -> Optional[str]:
        """The property to connect a *subject_class* node to an *object_class* one.

        Args:
            subject_class: The class of the relating end.
            object_class: The class of the related end.
            ifc_relationship: The IFC relationship the edge was read from, such as
                ``IfcRelAggregates``. A property derived from other ones is no
                candidate. Without it every property is.

        ``None`` when no ontology allows the pair. Decided once per pair and
        relationship and remembered until the ontologies change: a model asks the
        same few pairs thousands of times.
        """
        key = (subject_class, object_class, ifc_relationship)

        if key not in self._resolved:
            self._resolved[key] = self._choose(subject_class, object_class, ifc_relationship)

        return self._resolved[key]

    def _choose(
        self, subject_class: str, object_class: str, ifc_relationship: Optional[str]
    ) -> Optional[str]:
        subject_ancestors = self._ancestors_of(subject_class)
        object_ancestors = self._ancestors_of(object_class)
        # Per URI its closest entry: the entries of one property stay apart.
        candidates: Dict[str, Tuple[int, int, str]] = {}

        for properties in self._by_ontology.values():
            for prop in properties:
                derived_from = IFC_RELATIONSHIPS.get(prop.uri)
                if ifc_relationship and derived_from and ifc_relationship not in derived_from:
                    continue

                domain_steps = [subject_ancestors[d] for d in prop.domains if d in subject_ancestors]
                range_steps = [object_ancestors[r] for r in prop.ranges if r in object_ancestors]

                if not domain_steps or not range_steps:
                    continue

                # By closeness, then breadth, then URI, so the choice is the same on every
                # instance and after every restart rather than whatever the dictionary yields first.
                rank = (min(domain_steps) + min(range_steps), prop.breadth, prop.uri)
                if prop.uri not in candidates or rank < candidates[prop.uri]:
                    candidates[prop.uri] = rank

        if not candidates:
            return None

        ranked = sorted(candidates.values())

        if len(ranked) > 1:
            self.logger.info(
                "%s -> %s (%s) is allowed by %d properties; using %s over %s.",
                subject_class, object_class, ifc_relationship or "any relationship",
                len(ranked), ranked[0][2],
                ", ".join(rank[2] for rank in ranked[1:]),
            )

        return ranked[0][2]
