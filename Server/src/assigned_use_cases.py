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
# Assigned Use Cases
###############################################################################
"""The use cases this app is assigned to.

An admin assigns use cases to apps in the PlatformConfig Server. The assignment is
a Kafka ACL: the app's principal (``User:app-ifc-importer``) may read the use case's state
topic, ``ekkodale.gaeco.graph.public.<useCaseId>.current``. The broker leaves out
of its metadata every topic the client has no right on, so the assigned use cases
are the state topics this service sees with its own login. A broker without
authorization shows every topic, and with it every use case.

The event router refuses changes of an app in a use case it is not assigned, so
the use cases are only offered, and written, when assigned. The broker is asked
only when a request needs the answer, which is kept for a few seconds; an idle
service sends nothing.
"""
import asyncio
import time
import uuid
from typing import Callable, FrozenSet, Optional

from confluent_kafka.admin import AdminClient
from fastapi import HTTPException

from src import kafka_settings
from src.state_reader import use_case_of_state_topic


def _normalized(use_case_id: str) -> str:
    try:
        return str(uuid.UUID(use_case_id))
    except ValueError:
        return use_case_id


class AssignedUseCases:
    """Asks the broker which state topics this app sees."""

    #: How long an answer is kept.
    CACHE_S = 5.0

    #: How long the broker may take to answer.
    TIMEOUT_S = 10.0

    def __init__(
        self,
        kafka: kafka_settings.KafkaSettings,
        admin_factory: Callable[[dict], AdminClient] = AdminClient,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.kafka = kafka
        self._admin_factory = admin_factory
        self._clock = clock
        self._lock = asyncio.Lock()
        self._ids: FrozenSet[str] = frozenset()
        self._asked_at: Optional[float] = None

    async def ids(self) -> FrozenSet[str]:
        """The ids of the assigned use cases. 503 while the broker cannot be asked."""
        async with self._lock:
            if self._asked_at is None or self._clock() - self._asked_at >= self.CACHE_S:
                try:
                    self._ids = await asyncio.to_thread(self._ask)
                except Exception as error:  # noqa: BLE001 - any failure means: not known
                    raise HTTPException(
                        status_code=503,
                        detail=f"The use cases assigned to app {self.kafka.client_id} could not be "
                        f"read from Kafka: {error}",
                    ) from error
                self._asked_at = self._clock()
            return self._ids

    def _ask(self) -> FrozenSet[str]:
        # A client of its own per question: a kept one would talk to the broker while idle.
        admin = self._admin_factory(self.kafka.login())
        topics = admin.list_topics(timeout=self.TIMEOUT_S).topics
        return frozenset(filter(None, map(use_case_of_state_topic, topics)))

    async def is_assigned(self, use_case_id: str) -> bool:
        return _normalized(use_case_id) in await self.ids()

    async def require(self, use_case_id: str) -> None:
        """Raise 403 unless the app is assigned to the use case."""
        if not await self.is_assigned(use_case_id):
            raise HTTPException(
                status_code=403,
                detail=f"App {self.kafka.client_id} is not assigned to use case {use_case_id}. "
                "An admin assigns use cases to apps in PlatformConfig.",
            )


async def assigned_use_cases() -> AssignedUseCases:
    """The app's assigned use cases; a FastAPI dependency."""
    # From app, like the routes take the delivery service: built there with the login.
    from app import assignments

    return assignments
