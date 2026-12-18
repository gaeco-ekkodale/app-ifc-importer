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
# Replay Consumer
###############################################################################
"""The loop of every reader that keeps a service topic in memory.

The guideline, ontology and use case readers keep what they read in memory only
and read their topic from its first offset on every start. The service topics are
compacted and hold the current state of every key, so that rebuilds exactly what
the service publishes. They store no read position: a position is only worth
keeping next to the state it produced, and this state does not survive a restart.

Partition 0 is assigned directly and read with ``read_committed``. The end of the
committed data (``PARTITION_EOF``) is where the reader has caught up: every
transaction of the single writer is complete there, and only then is the catalog
complete (the catch-up rule). Messages follow the contract: ``ce_type`` says what
a value is, an empty value is a tombstone whatever its type, the key is the
identity, and what is unknown or unreadable is skipped and logged.

A missing topic is looked for again after 1, 2, 4 ... up to 60 s; until it exists
there is nothing to catch up with. Any other failure restarts the reader from the
first offset after a growing pause: the catalog is rebuilt in place, so it stays
usable meanwhile.
"""
import asyncio
import logging
from typing import Dict, List, Optional
from urllib.parse import unquote

from confluent_kafka import Consumer, KafkaError, KafkaException, OFFSET_BEGINNING, TopicPartition

from src import kafka_settings
from src.kafka_log import KafkaConnectionLog

#: Errors of a topic that does not exist (yet).
MISSING_TOPIC = (
    KafkaError.UNKNOWN_TOPIC_OR_PART,
    KafkaError._UNKNOWN_TOPIC,
    KafkaError._UNKNOWN_PARTITION,
    KafkaError.UNKNOWN_TOPIC_ID,
)


class ReplayConsumer:
    """Reads one compacted topic from its first offset. Subclasses say what a message means.

    Attributes:
        KIND: What the topic carries, for the consumer group and the log.
        TOPIC: The topic.
        catalog: What the messages are applied to. It has ``is_caught_up`` and
            ``mark_caught_up()``, which this class sets once the topic has been
            read to its end.
    """

    KIND: str
    TOPIC: str

    #: The longest pause before the reader tries again.
    MAX_BACKOFF_S = 60.0

    #: How many messages one poll hands over at most.
    BATCH_SIZE = 500

    def __init__(self, kafka: kafka_settings.KafkaSettings, logger: logging.Logger, catalog):
        self.kafka = kafka
        self.logger = logger
        self.catalog = catalog
        self.connection = KafkaConnectionLog(logger, kafka.group(self.KIND))
        self.last_error: Optional[str] = None

    # -- what a subclass decides ---------------------------------------------

    def apply(self, key: str, ce_type: str, value: Optional[bytes]) -> None:
        """Apply one message; ``value`` is ``None`` for a tombstone. Raise ValueError to skip it."""
        raise NotImplementedError

    def summary(self) -> str:
        """What the catalog holds, for the log once it has caught up."""
        raise NotImplementedError

    def on_caught_up(self) -> None:
        """Called each time the reader reaches the end of the committed data."""

    # -- the loop ------------------------------------------------------------

    def create_consumer(self) -> Consumer:
        return Consumer({**kafka_settings.reader_config(self.kafka, self.KIND), **self.connection.settings()})

    async def consume(self) -> None:
        """Read the topic until cancelled, restarting after failures."""
        delay = 1.0
        while True:
            try:
                await self._read()
                delay = 1.0
            except _MissingTopic:
                if not self.catalog.is_caught_up:
                    self.catalog.mark_caught_up()
                    self.logger.info(
                        "%s: %s does not exist yet, nothing to catch up with.", self.KIND, self.TOPIC
                    )
                await asyncio.sleep(delay)
                delay = min(delay * 2, self.MAX_BACKOFF_S)
            except Exception as error:  # noqa: BLE001 - every failure restarts the reader
                self.last_error = str(error)
                self.logger.warning("%s reader restarts in %ss: %s", self.KIND, delay, error)
                await asyncio.sleep(delay)
                delay = min(delay * 2, self.MAX_BACKOFF_S)

    async def _read(self) -> None:
        consumer = self.create_consumer()
        try:
            consumer.assign([TopicPartition(self.TOPIC, 0, OFFSET_BEGINNING)])
            while True:
                messages = await asyncio.to_thread(consumer.consume, self.BATCH_SIZE, 1.0)
                if messages:
                    self.connection.reachable()
                for message in messages:
                    self.handle_message(message)
        finally:
            consumer.close()

    def handle_message(self, message) -> None:
        """Apply one message, or react to the event the client reports in its place."""
        error = message.error()
        if error is not None:
            if error.code() == KafkaError._PARTITION_EOF:
                self._caught_up()
                return
            if error.code() in MISSING_TOPIC:
                raise _MissingTopic(str(error))
            raise KafkaException(error)

        key = (message.key() or b"").decode("utf-8", errors="replace")
        ce_type = decode_headers(message.headers()).get("ce_type", "")
        try:
            self.apply(key, ce_type, message.value())
        # ValueError covers a body that is no JSON or no UTF-8, or one that names
        # another id than its key. AttributeError and TypeError are a body of the
        # wrong shape, such as an object where a list belongs.
        except (ValueError, AttributeError, TypeError) as exception:
            self.logger.error(
                "Skipping %s @%s (%s, key %s): %s",
                self.TOPIC, message.offset(), ce_type or "no ce_type", key, exception,
            )

    def _caught_up(self) -> None:
        self.last_error = None
        if not self.catalog.is_caught_up:
            self.catalog.mark_caught_up()
            self.logger.info(
                "%s reader has caught up with %s: %s.", self.KIND, self.TOPIC, self.summary()
            )
        self.on_caught_up()


class _MissingTopic(Exception):
    """The topic does not exist (yet)."""


def key_parts(key: str) -> List[str]:
    """The parts of a key with several parts: split at ``/``, then percent-decode each."""
    return [unquote(part) for part in key.split("/")]


def decode_headers(headers) -> Dict[str, str]:
    """The Kafka headers as plain strings."""
    return {
        name: (
            value.decode("utf-8", errors="replace") if isinstance(value, bytes)
            else ("" if value is None else str(value))
        )
        for name, value in headers or []
    }
