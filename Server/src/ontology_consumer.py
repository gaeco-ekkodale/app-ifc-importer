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
# Ontology Consumer
###############################################################################
"""Keeps :class:`~src.ontology_relations.OntologyRelations` current.

Reads ``ekkodale.gaeco.core-ontology.public.ontologies`` (``Gaeco.Ontology``): one
``OntologyUpserted`` per ontology under the key ``<ontologyId>``, the full state of
the ontology; a tombstone deletes it. Only the ``Relations`` and the superclasses of
the ``Classes`` are kept - the object properties the relations of an IFC model are
named after, and the hierarchy that says which classes they apply to.
"""
import json
import logging
from typing import Optional

from src import kafka_settings
from src.ontology_relations import OntologyRelations, read_object_properties, read_superclasses
from src.replay_consumer import ReplayConsumer

ONTOLOGY_UPSERTED = "OntologyUpserted"


class OntologyConsumer(ReplayConsumer):
    """Reads the ontology topic of the Ontology Service."""

    KIND = "ontologies"
    TOPIC = kafka_settings.ONTOLOGY_TOPIC

    def __init__(self, kafka: kafka_settings.KafkaSettings, logger: logging.Logger, relations: OntologyRelations):
        super().__init__(kafka, logger, relations)
        self.relations = relations

    def summary(self) -> str:
        ontologies, properties = self.relations.counts()
        return f"{properties} object properties from {ontologies} ontology(s)"

    def apply(self, key: str, ce_type: str, value: Optional[bytes]) -> None:
        if not key:
            raise ValueError("the message has no key")

        if value is None:
            if self.relations.remove(key):
                self.logger.info("Ontology %s deleted.", key)
            return

        if ce_type != ONTOLOGY_UPSERTED:
            return  # a newer contract version

        event = json.loads(value.decode("utf-8"))
        if not isinstance(event, dict):
            raise ValueError("the body is no object")
        if event.get("OntologyId") not in (None, key):
            raise ValueError(f"the body names ontology {event.get('OntologyId')}")

        properties = read_object_properties(event.get("Relations") or [])
        superclasses = read_superclasses(event.get("Classes") or [])
        self.relations.put(key, properties, superclasses)
        self.logger.info(
            "Ontology %s (%s): %d object properties with a subject and an object.",
            key, event.get("Name") or key, len(properties),
        )
