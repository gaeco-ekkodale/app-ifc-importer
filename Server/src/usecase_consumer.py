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
# Use Case Consumer
###############################################################################
"""Knows the use cases, and tells the state reader which state topics to read.

Reads ``ekkodale.gaeco.core-use-case.public.usecases`` (``Gaeco.UseCase``):
``UseCaseUpserted`` under the key ``<useCaseId>``; a tombstone deletes the use
case. The state topic of a use case is ``ekkodale.gaeco.graph.public.<id>.current``;
the use cases are learned here, never by listing topics.
"""
import json
import logging
import uuid
from typing import Callable, Dict, List, Optional

from src import kafka_settings
from src.replay_consumer import ReplayConsumer

USECASE_TOPIC = "ekkodale.gaeco.core-use-case.public.usecases"
USECASE_UPSERTED = "UseCaseUpserted"


class UseCases:
    """The use cases read so far, by id, with listeners for changes.

    Attributes:
        upserted: Called with the id of every use case that appears.
        deleted: Called with the id of every use case that is deleted.
    """

    def __init__(self):
        self._names: Dict[str, str] = {}
        self._caught_up = False
        self.upserted: List[Callable[[str], None]] = []
        self.deleted: List[Callable[[str], None]] = []

    @property
    def is_caught_up(self) -> bool:
        return self._caught_up

    def mark_caught_up(self) -> None:
        self._caught_up = True

    @property
    def ids(self) -> List[str]:
        return list(self._names)

    def name_of(self, use_case_id: str) -> Optional[str]:
        return self._names.get(use_case_id)

    def put(self, use_case_id: str, name: str) -> None:
        new = use_case_id not in self._names
        self._names[use_case_id] = name
        if new:
            for listener in self.upserted:
                listener(use_case_id)

    def remove(self, use_case_id: str) -> bool:
        if self._names.pop(use_case_id, None) is None:
            return False
        for listener in self.deleted:
            listener(use_case_id)
        return True


class UseCaseConsumer(ReplayConsumer):
    """Reads the use case topic of the UseCase Service."""

    KIND = "usecases"
    TOPIC = USECASE_TOPIC

    def __init__(self, kafka: kafka_settings.KafkaSettings, logger: logging.Logger, use_cases: UseCases):
        super().__init__(kafka, logger, use_cases)
        self.use_cases = use_cases

    def summary(self) -> str:
        return f"{len(self.use_cases.ids)} use case(s)"

    def apply(self, key: str, ce_type: str, value: Optional[bytes]) -> None:
        try:
            use_case_id = str(uuid.UUID(key))
        except ValueError:
            if value is None:
                return  # a tombstone of a key this contract does not know
            raise ValueError("the key is no use case id")

        if value is None:
            if self.use_cases.remove(use_case_id):
                self.logger.info("Use case %s deleted.", use_case_id)
            return

        if ce_type != USECASE_UPSERTED:
            return  # a newer contract version

        event = json.loads(value.decode("utf-8"))
        if not isinstance(event, dict):
            raise ValueError("the body is no object")
        if event.get("UseCaseId") not in (None, key, use_case_id):
            raise ValueError(f"the body names use case {event.get('UseCaseId')}")

        self.use_cases.put(use_case_id, event.get("Name") or use_case_id)
