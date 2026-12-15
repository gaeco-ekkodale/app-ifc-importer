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
# Guideline Consumer
###############################################################################
"""Keeps :class:`~src.guideline_catalog.Guidelines` current.

Reads ``ekkodale.gaeco.core-guideline.public.guidelines`` (``Gaeco.Guideline``), two
kinds of key on one compacted topic:

- ``guideline/<guidelineId>``: ``GuidelineUpserted``, the header. It makes the
  guideline the one read last, which wins a class code two guidelines both define.
  A tombstone deletes the guideline with its classifications.
- ``classification/<guidelineId>/<identifier>``: ``ClassificationUpserted``, the
  complete classification, which replaces whatever was kept of it. A tombstone
  removes it, and so does one with ``ReferencedOnly``.

The key is the identity: an upsert whose body names another guideline is skipped.
"""
import json
import logging
from typing import Any, Dict, Optional

from src import kafka_settings
from src.guideline_catalog import Guidelines
from src.replay_consumer import ReplayConsumer, key_parts

GUIDELINE_UPSERTED = "GuidelineUpserted"
CLASSIFICATION_UPSERTED = "ClassificationUpserted"


class GuidelineConsumer(ReplayConsumer):
    """Reads the guideline topic of the Guideline Service."""

    KIND = "guidelines"
    TOPIC = kafka_settings.GUIDELINE_TOPIC

    def __init__(self, kafka: kafka_settings.KafkaSettings, logger: logging.Logger, guidelines: Guidelines):
        super().__init__(kafka, logger, guidelines)
        self.guidelines = guidelines

    def summary(self) -> str:
        guidelines, classes = self.guidelines.counts()
        return f"{classes} classification(s) from {guidelines} guideline(s)"

    def apply(self, key: str, ce_type: str, value: Optional[bytes]) -> None:
        parts = key_parts(key)

        if len(parts) == 2 and parts[0] == "guideline" and parts[1]:
            self._apply_guideline(parts[1], ce_type, value)
        elif len(parts) == 3 and parts[0] == "classification" and parts[1] and parts[2]:
            self._apply_classification(parts[1], parts[2], ce_type, value)
        elif value is not None and ce_type in (GUIDELINE_UPSERTED, CLASSIFICATION_UPSERTED):
            raise ValueError(f"the key is no key of {ce_type}")
        # Anything else belongs to a newer contract version and is skipped quietly.

    def _apply_guideline(self, guideline_id: str, ce_type: str, value: Optional[bytes]) -> None:
        if value is None:
            if self.guidelines.remove_guideline(guideline_id):
                self.logger.info("Guideline %s deleted.", guideline_id)
            return

        if ce_type != GUIDELINE_UPSERTED:
            return

        event = _read(value, guideline_id)
        self.guidelines.upsert_guideline(guideline_id)
        self.logger.info("Guideline %s (%s) upserted.", guideline_id, event.get("Name") or "")

    def _apply_classification(
        self, guideline_id: str, identifier: str, ce_type: str, value: Optional[bytes]
    ) -> None:
        if value is None:
            self.guidelines.remove_classification(guideline_id, identifier)
            return

        if ce_type != CLASSIFICATION_UPSERTED:
            return

        classification = _read(value, guideline_id).get("Classification") or {}
        if classification.get("Identifier") not in (None, identifier):
            raise ValueError(f"the body names classification {classification.get('Identifier')}")

        # Debug only: reading the topic goes through thousands of them.
        if self.guidelines.upsert_classification(guideline_id, {"Identifier": identifier, **classification}) is None:
            self.logger.debug("Classification %s of guideline %s classifies nothing.", identifier, guideline_id)


def _read(value: bytes, guideline_id: str) -> Dict[str, Any]:
    """The JSON body of an upsert. Raises ValueError if it is unusable or names another guideline."""
    event = json.loads(value.decode("utf-8"))

    if not isinstance(event, dict):
        raise ValueError("the body is no object")
    if event.get("GuidelineId") not in (None, guideline_id):
        raise ValueError(f"the body names guideline {event.get('GuidelineId')}")

    return event
