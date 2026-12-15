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
# Graph Writer
###############################################################################
"""Writes the graph data of an upload into this app's inbox.

The inbox ``ekkodale.gaeco.graph.inbox.<client id>`` is the only graph topic this app may
write. The event router applies what arrives there, checks it against the rights of
the use case it names and publishes the result on the state topics. The contract is
core-event-router ``docs/developer/06-contract.md``; this module follows its rules:

- One upload is one **snapshot batch** with the upload's id as ``Source``: the
  complete state of that upload in its use case. Whatever an earlier snapshot of the
  same upload had and this one lacks, the router withdraws. An empty snapshot removes
  the upload from the use case.
- One batch is one Kafka transaction, closed by ``BatchCompleted``. The producer has
  a fixed transactional id (``app-ifc-importer.import``); ``init_transactions`` aborts what a
  crashed instance left open.
- Every message carries the CloudEvents headers, the ``Source`` as key and a
  PascalCase JSON body without null properties; values are strings.
"""
import json
import logging
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Mapping, Optional, Sequence

from confluent_kafka import KafkaException, Producer

from src.kafka_settings import KafkaSettings

NODE_UPSERTED = "NodeUpserted"
RELATION_UPSERTED = "RelationUpserted"
BATCH_COMPLETED = "BatchCompleted"


@dataclass(frozen=True)
class NodeUpserted:
    """A node of a snapshot: it exists, with these values of this source.

    Attributes:
        node_id: The node GUID.
        classification: The guideline classification identifier.
        values: Property identifier -> value; ``None`` means "explicitly empty".
    """

    node_id: str
    classification: str
    values: Mapping[str, Optional[str]]


@dataclass(frozen=True)
class RelationUpserted:
    """A relation of a snapshot, ``Predicate`` being the full URI of an object property."""

    subject: str
    predicate: str
    object: str


class GraphDeliveryError(Exception):
    """A batch could not be committed. Nothing of it is visible unless ``may_be_committed``.

    Attributes:
        may_be_committed: The commit failed in a way that leaves its outcome unknown.
            A snapshot can simply be sent again: it states the same complete state.
    """

    def __init__(self, message: str, may_be_committed: bool = False):
        super().__init__(message)
        self.may_be_committed = may_be_committed


class GraphWriter:
    """Sends snapshot batches into the inbox, one transaction at a time."""

    #: The broker allows a transaction up to 15 minutes; a large model takes a while.
    TRANSACTION_TIMEOUT_MS = 900_000

    #: How long creating the producer waits for the broker to set up its transactions.
    INIT_TIMEOUT_S = 30.0

    #: How long a commit may take before it is asked again.
    COMMIT_TIMEOUT_S = 60.0

    def __init__(
        self,
        kafka: KafkaSettings,
        logger: logging.Logger,
        producer_factory: Callable[[dict], Producer] = Producer,
    ):
        self.kafka = kafka
        self.logger = logger
        self.inbox = f"ekkodale.gaeco.graph.inbox.{kafka.client_id}"
        self._producer_factory = producer_factory
        self._producer: Optional[Producer] = None
        # One transaction at a time per producer.
        self._lock = threading.Lock()

    def send_snapshot(
        self,
        use_case_id: str,
        source: str,
        nodes: Sequence[NodeUpserted],
        relations: Sequence[RelationUpserted],
        actor: Optional[str] = None,
    ) -> str:
        """Send the complete state of one source as one snapshot batch.

        Blocks until the transaction is committed; call it from a worker thread.

        Args:
            use_case_id: The use case the batch is written through, a GUID.
            source: The sub-source, here the upload id.
            nodes: Every node of the source, sent before the relations.
            relations: Every relation the source asserts.
            actor: The Keycloak ``sub`` of the user who triggered it, if any.

        Returns:
            The batch id.

        Raises:
            ValueError: No use case or no source.
            GraphDeliveryError: The batch was not committed (or its outcome is unknown).
        """
        if not use_case_id or not use_case_id.strip():
            raise ValueError("A use case ID is required to write graph data.")
        if not source:
            raise ValueError("A source is required for a snapshot batch.")

        batch_id = str(uuid.uuid4())
        common = {
            "UseCaseId": use_case_id.strip().lower(),
            "Source": source,
            "Actor": actor,
            "BatchId": batch_id,
        }

        with self._lock:
            producer = self._ensure_producer()
            producer.begin_transaction()
            try:
                for node in nodes:
                    self._produce(producer, NODE_UPSERTED, source, {
                        **common,
                        "NodeId": node.node_id,
                        "Classification": node.classification,
                        "Values": {
                            key: None if value is None else str(value)
                            for key, value in node.values.items()
                        },
                    })
                for relation in relations:
                    self._produce(producer, RELATION_UPSERTED, source, {
                        **common,
                        "Subject": relation.subject,
                        "Predicate": relation.predicate,
                        "Object": relation.object,
                    })
                self._produce(producer, BATCH_COMPLETED, source, {**common, "Mode": "Snapshot"})
            except Exception as error:
                self._abort(producer)
                raise GraphDeliveryError(f"Could not send batch {batch_id}: {error}") from error

            self._commit(producer, batch_id)

        self.logger.info(
            "Sent snapshot batch %s of %s to use case %s: %d node(s), %d relation(s).",
            batch_id, source, use_case_id, len(nodes), len(relations),
        )
        return batch_id

    # -- the producer --------------------------------------------------------

    def _ensure_producer(self) -> Producer:
        """The transactional producer, created on first use: the broker may not be up at start."""
        if self._producer is None:
            producer = self._producer_factory({
                **self.kafka.login(),
                "transactional.id": self.kafka.group("import"),
                "transaction.timeout.ms": self.TRANSACTION_TIMEOUT_MS,
                "allow.auto.create.topics": False,
                "compression.type": "zstd",
            })
            producer.init_transactions(self.INIT_TIMEOUT_S)
            self._producer = producer
        return self._producer

    def _produce(self, producer: Producer, ce_type: str, key: str, body: dict) -> None:
        """One inbox message, waiting for room in the local queue if need be."""
        body = {name: value for name, value in body.items() if value is not None}
        headers = [
            ("ce_specversion", b"1.0"),
            ("ce_type", ce_type.encode()),
            ("ce_id", str(uuid.uuid4()).encode()),
            ("ce_source", self.kafka.client_id.encode()),
            ("ce_time", _now().encode()),
            ("content-type", b"application/json"),
        ]
        value = json.dumps(body, ensure_ascii=False).encode("utf-8")

        while True:
            try:
                producer.produce(self.inbox, key=key.encode("utf-8"), value=value, headers=headers)
                break
            except BufferError:
                producer.poll(1)
        producer.poll(0)

    def _commit(self, producer: Producer, batch_id: str) -> None:
        deadline = time.monotonic() + 3 * self.COMMIT_TIMEOUT_S
        while True:
            try:
                producer.commit_transaction(self.COMMIT_TIMEOUT_S)
                return
            except KafkaException as exception:
                error = exception.args[0]
                if error.retriable() and time.monotonic() < deadline:
                    continue  # the commit may be under way: ask again
                if error.txn_requires_abort():
                    self._abort(producer)
                    raise GraphDeliveryError(
                        f"Batch {batch_id} was aborted: {error}"
                    ) from exception
                # Fatal (e.g. fenced) or still failing: the outcome is unknown, and the
                # producer cannot be used any more.
                self._producer = None
                raise GraphDeliveryError(
                    f"The outcome of batch {batch_id} is unknown: {error}", may_be_committed=True
                ) from exception

    def _abort(self, producer: Producer) -> None:
        try:
            producer.abort_transaction(self.COMMIT_TIMEOUT_S)
        except KafkaException as exception:
            self.logger.warning("Could not abort the transaction, the producer is rebuilt: %s", exception)
            self._producer = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
