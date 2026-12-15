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
# Guideline Catalog
###############################################################################
"""What an IFC element and its values are called on the platform.

A guideline is the platform's dictionary: its classifications are the classes a
node can be an instance of, and each classification lists the properties it
carries. For IFC that is the bSDD view of IFC 4.3, which is why this replaces
both the configured class namespace and the bSDD API - the identifiers come
from the same place the Excel importer and the InstanceService read them from.

An element is looked up by its IFC class name, which is the classification's
``Code``. A value is looked up by the property set it sits in and its IFC name:
the pset has to be part of the key, because IFC reuses property names across
psets (``Status`` is both an attribute and in ``Pset_WallCommon``). What the
value is published under is the assigned property's ``Identifier`` - for IFC a
bSDD property URI, the key access rights and stored values are kept by.

The catalog is fed by :class:`~src.guideline_consumer.GuidelineConsumer`, one
classification at a time, from the events the Guideline Service publishes
(``Gaeco.Guideline``).
"""
import sys
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional, Tuple

#: The property set IFC entity attributes (Name, Description, ...) are filed
#: under in a guideline, as opposed to a real pset.
ATTRIBUTES = "Attributes"


@dataclass(frozen=True)
class GuidelineClass:
    """One classification, reduced to what an import needs.

    Attributes:
        identifier: The classification identifier a node is published with.
        properties: ``(property set name, property code) -> property identifier``.
    """

    identifier: str
    properties: Mapping[Tuple[str, str], str]

    def property_for(self, property_set: str, name: str) -> Optional[str]:
        """The identifier of a value named *name* in *property_set*, if the class has it."""
        return self.properties.get((property_set, name))


def read_classification(classification: Mapping[str, Any]) -> Optional[Tuple[str, GuidelineClass]]:
    """The code of a ``ClassificationContent`` and what an import needs of it.

    ``None`` for a classification without a code or an identifier, or one the
    domain does not list (``ReferencedOnly``, only a parent or child of a listed
    one): neither classifies an element.

    A property is keyed by its property set name and its code: its ``Code``, or
    the last segment of its identifier when empty, as throughout the IFC
    guideline (``.../prop/IsExternal``). It is published under the assigned
    property's identifier, else the classification property's own. Of
    duplicates within a classification (IFC has some) the first is kept.

    Raises:
        AttributeError: A part of the content that should be an object is not.
    """
    code, identifier = classification.get("Code"), classification.get("Identifier")

    if not code or not identifier or classification.get("ReferencedOnly"):
        return None

    properties: Dict[Tuple[str, str], str] = {}

    for assigned in classification.get("Properties") or []:
        prop = assigned.get("Property") or {}
        prop_identifier = prop.get("Identifier") or assigned.get("Identifier")

        if not prop_identifier:
            continue

        property_set = (assigned.get("PropertySet") or {}).get("Name") or ""
        prop_code = prop.get("Code") or prop_identifier.rstrip("/").rsplit("/", 1)[-1]
        # The catalog stays resident for the whole run: IFC repeats the same few thousand set
        # names, codes and identifiers across ~246,000 entries, so share one copy of each.
        key = (sys.intern(property_set), sys.intern(prop_code))
        properties.setdefault(key, sys.intern(prop_identifier))

    return code, GuidelineClass(identifier, properties)


class _Guideline:
    """The classifications of one guideline, by identifier and by code."""

    __slots__ = ("by_identifier", "by_code")

    def __init__(self):
        # The events name a classification by its identifier, and its code can
        # change from one upload to the next.
        self.by_identifier: Dict[str, Tuple[str, GuidelineClass]] = {}
        self.by_code: Dict[str, str] = {}

    def class_for(self, code: str) -> Optional[GuidelineClass]:
        identifier = self.by_code.get(code)
        return None if identifier is None else self.by_identifier[identifier][1]

    def put(self, code: str, guideline_class: GuidelineClass) -> None:
        identifier = guideline_class.identifier
        previous = self.by_identifier.get(identifier)

        # Only a changed code needs the previous entry taken out first; doing
        # so on every upsert would search the guideline each time.
        if previous is not None and previous[0] != code:
            self.remove(identifier)

        self.by_identifier[identifier] = (code, guideline_class)
        self.by_code[code] = identifier

    def remove(self, identifier: str) -> bool:
        entry = self.by_identifier.pop(identifier, None)

        if entry is None:
            return False

        code = entry[0]

        if self.by_code.get(code) == identifier:
            del self.by_code[code]

            # Another classification of the guideline with the same code, if
            # there is one, takes over rather than leaving the code unknown.
            for other, (other_code, _) in self.by_identifier.items():
                if other_code == code:
                    self.by_code[code] = other

        return True


class Guidelines:
    """The classifications of every guideline consumed so far.

    Kept per guideline so a deleted guideline takes exactly its own classes with
    it. A class code found in two guidelines resolves to the one whose
    ``GuidelineUpserted`` arrived last: a new version is uploaded as a guideline
    of its own before the old one is deleted, and in between the new one wins.

    Complete only once the consumer has replayed the topic up to where it stood
    at startup (:attr:`is_caught_up`).
    """

    def __init__(self):
        self._by_guideline: Dict[str, _Guideline] = {}
        self._caught_up = False

    @property
    def is_empty(self) -> bool:
        """Whether no guideline has contributed a single classification yet."""
        return not any(guideline.by_code for guideline in self._by_guideline.values())

    @property
    def is_caught_up(self) -> bool:
        """Whether everything published before this service started has been read."""
        return self._caught_up

    def mark_caught_up(self) -> None:
        """Note that the replay at startup is complete. Stays so for the run."""
        self._caught_up = True

    def counts(self) -> Tuple[int, int]:
        """The number of guidelines, and of the classes they classify by."""
        return (
            len(self._by_guideline),
            sum(len(guideline.by_code) for guideline in self._by_guideline.values()),
        )

    def upsert_guideline(self, guideline_id: str) -> None:
        """Make a guideline the one consumed last, adding it if it is new."""
        guideline = self._by_guideline.pop(guideline_id, None)
        self._by_guideline[guideline_id] = guideline if guideline is not None else _Guideline()

    def upsert_classification(
        self, guideline_id: str, classification: Mapping[str, Any]
    ) -> Optional[GuidelineClass]:
        """Replace one classification of a guideline with *classification*.

        Returns what is kept of it, or ``None`` when it cannot classify
        anything (see :func:`read_classification`); the entry under its
        identifier is then dropped.
        """
        guideline = self._by_guideline.get(guideline_id)

        if guideline is None:
            guideline = self._by_guideline[guideline_id] = _Guideline()

        read = read_classification(classification)

        if read is None:
            identifier = classification.get("Identifier")
            if identifier:
                guideline.remove(identifier)
            return None

        code, guideline_class = read
        guideline.put(code, guideline_class)
        return guideline_class

    def remove_classification(self, guideline_id: str, identifier: str) -> bool:
        """Drop one classification of a guideline. Returns whether it was known."""
        guideline = self._by_guideline.get(guideline_id)
        return guideline is not None and guideline.remove(identifier)

    def remove_guideline(self, guideline_id: str) -> bool:
        """Drop a guideline's classes. Returns whether it was known."""
        return self._by_guideline.pop(guideline_id, None) is not None

    def class_for(self, code: str) -> Optional[GuidelineClass]:
        """The classification an element of IFC class *code* is an instance of."""
        for guideline in reversed(self._by_guideline.values()):
            guideline_class = guideline.class_for(code)
            if guideline_class is not None:
                return guideline_class

        return None
