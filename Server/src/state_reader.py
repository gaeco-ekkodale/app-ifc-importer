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
# Graph State Reader
###############################################################################
"""Reads the state topics of the use cases and keeps the building list current.

One state topic per use case, ``ekkodale.gaeco.graph.public.<useCaseId>.current``,
written by the event router alone. A use case is read while it exists (the use case
reader, :mod:`src.usecase_consumer`) and its state topic is visible to this app.
A state topic is visible once an admin has assigned the use case to the app in
PlatformConfig (the ACL that lets ``app-ifc-importer`` read it). Which ones are visible is followed by one consumer subscribed to the
pattern of the state topics: librdkafka refreshes the metadata every 30 s and
rebalances when the matching topics change; that consumer pauses what it is
assigned and fetches nothing. A use case that is no longer visible is stopped and
hidden: its rows and position stay, the app offers only assigned use cases
(:mod:`src.assigned_use_cases`), and once visible again it resumes from the saved
position. Only a deleted use case loses its rows. An unassigned one is never read.

A Robust reader (core-event-router ``docs/developer/06-contract.md``, section 6): the position, the
topic id and a generation are saved with the data, in one transaction, and only
if the position is still the one the chunk started from. When it starts reading a
topic it resumes only if the topic id matches, the position lies inside the
partition and no unread message is older than the topic's ``delete.retention.ms``;
otherwise it rebuilds from the first offset under a new generation, keeping the
old rows until the end of the committed data. An empty topic never replaces data.
Any failure restarts the reader of that use case after 1, 2, 4 ... up to 60 s.

What is kept (:mod:`src.features.projection.models`): the active buildings and
portfolios and every relation; from them the building list is derived after each
saved chunk (:func:`derive_projects`).
"""
import asyncio
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple, Union

from confluent_kafka import Consumer, KafkaError, KafkaException, TopicCollection, TopicPartition
from confluent_kafka.admin import AdminClient, ConfigResource, ResourceType
from sqlalchemy import and_, bindparam, delete, func, or_, select, update

from src import kafka_settings
from src.kafka_log import KafkaConnectionLog
from src.features.project.crud import delete_projects_of, replace_projects
from src.features.project.schemas import ProjectCreate
from src.features.projection.models import StateCheckpointORM, StateNodeORM, StateRelationORM
from src.replay_consumer import key_parts

BUILDING_CLASSIFICATION = os.getenv("BUILDING_CLASSIFICATION", "https://ibpdi.org/ontology/2.0/Building")
PORTFOLIO_CLASSIFICATION = os.getenv("PORTFOLIO_CLASSIFICATION", "https://ibpdi.org/ontology/2.0/Portfolio")

# Property identifiers, not names: the platform keys values by identifier.
BUILDING_CODE_PROPERTY = os.getenv(
    "BUILDING_CODE_PROPERTY", "https://ibpdi.org/ontology/2.0/Building/BuildingCode"
)
BUILDING_NAME_PROPERTY = os.getenv(
    "BUILDING_NAME_PROPERTY", "https://ibpdi.org/ontology/2.0/Building/Name"
)

#: Shown when a building carries no name of its own.
UNNAMED_BUILDING = "Unnamed Building"

NODE_UPSERTED = "NodeUpserted"
RELATION_UPSERTED = "RelationUpserted"

#: Errors of a topic that does not exist (yet), or no longer.
GONE = (
    KafkaError.UNKNOWN_TOPIC_OR_PART,
    KafkaError.UNKNOWN_TOPIC_ID,
    KafkaError._UNKNOWN_PARTITION,
    KafkaError._UNKNOWN_TOPIC,
)

#: How many keys one statement names at most.
_BLOCK = 500


_STATE_TOPIC_PREFIX = "ekkodale.gaeco.graph.public."
_STATE_TOPIC_SUFFIX = ".current"

#: Every state topic, as a subscription pattern.
STATE_TOPIC_PATTERN = r"^ekkodale\.gaeco\.graph\.public\..*\.current$"


def state_topic(use_case_id: str) -> str:
    return f"{_STATE_TOPIC_PREFIX}{use_case_id}{_STATE_TOPIC_SUFFIX}"


def use_case_of_state_topic(topic: str) -> Optional[str]:
    """The use case id of a state topic; ``None`` for any other topic."""
    if not (topic.startswith(_STATE_TOPIC_PREFIX) and topic.endswith(_STATE_TOPIC_SUFFIX)):
        return None
    try:
        return str(uuid.UUID(topic[len(_STATE_TOPIC_PREFIX):-len(_STATE_TOPIC_SUFFIX)]))
    except ValueError:
        return None


def _is(classification: str, wanted: str) -> bool:
    return (classification or "").casefold() == wanted.casefold()


def is_kept(classification: str) -> bool:
    """Whether nodes of this classification are kept: buildings and portfolios."""
    return _is(classification, BUILDING_CLASSIFICATION) or _is(classification, PORTFOLIO_CLASSIFICATION)


# -- messages ------------------------------------------------------------------

@dataclass(frozen=True)
class NodeEntry:
    node_id: str
    classification: str
    active: bool
    values: Dict[str, Optional[str]]


@dataclass(frozen=True)
class RelationEntry:
    subject: str
    predicate: str
    object: str


#: The last message per key of a chunk: an entry, or ``None`` for a tombstone.
Chunk = Dict[str, Union[NodeEntry, RelationEntry, None]]


def take(chunk: Chunk, key: str, ce_type: str, value: Optional[bytes]) -> None:
    """Add one message to the chunk, the last per key counting.

    Raises:
        ValueError: The message is malformed; it is skipped and logged.
    """
    parts = key_parts(key)
    is_node = len(parts) == 2 and parts[0] == "node" and parts[1]
    is_relation = len(parts) == 4 and parts[0] == "rel" and all(parts[1:])

    if value is None:
        if is_node or is_relation:
            chunk[key] = None
        return  # batch/... and keys of a newer contract version

    if ce_type not in (NODE_UPSERTED, RELATION_UPSERTED):
        return  # BatchApplied is for the writer of a batch; the rest is newer

    if ce_type == NODE_UPSERTED and not is_node or ce_type == RELATION_UPSERTED and not is_relation:
        raise ValueError(f"the key is no key of {ce_type}")

    body = json.loads(value.decode("utf-8"))
    if not isinstance(body, dict):
        raise ValueError("the body is no object")

    if is_node:
        if body.get("NodeId") not in (None, parts[1]):
            raise ValueError(f"the body names node {body.get('NodeId')}")
        if not body.get("Classification") or not body.get("Status"):
            raise ValueError("a node without Classification or Status")
        chunk[key] = NodeEntry(
            node_id=parts[1],
            classification=body["Classification"],
            active=body["Status"] == "Active",
            values=dict(body.get("Values") or {}),
        )
    else:
        chunk[key] = RelationEntry(parts[1], parts[2], parts[3])


# -- the database --------------------------------------------------------------

def _insert(session, table):
    if session.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    return insert(table)


class PositionMoved(Exception):
    """Another reader moved the saved position: the chunk was rolled back."""


class StateStore:
    """The state tables of the use cases, written a chunk at a time."""

    def __init__(self, session_factory):
        self.session_factory = session_factory

    async def checkpoint(self, topic: str) -> Optional[StateCheckpointORM]:
        async with self.session_factory() as session:
            return await session.get(StateCheckpointORM, topic)

    async def has_data(self, use_case_id: str) -> bool:
        async with self.session_factory() as session:
            for model in (StateNodeORM, StateRelationORM):
                row = await session.execute(select(model.use_case_id).where(model.use_case_id == use_case_id).limit(1))
                if row.first() is not None:
                    return True
        return False

    async def begin_rebuild(self, use_case_id: str, topic: str, first: int, topic_id: str) -> int:
        """Start reading the topic again under a new generation. The rows stay until the sweep."""
        async with self.session_factory() as session:
            highest = 0
            for model in (StateNodeORM, StateRelationORM):
                found = await session.scalar(
                    select(func.max(model.generation)).where(model.use_case_id == use_case_id)
                )
                highest = max(highest, found or 0)
            checkpoint = await session.get(StateCheckpointORM, topic)
            generation = max(highest, checkpoint.generation if checkpoint else 0) + 1

            if checkpoint is None:
                session.add(StateCheckpointORM(
                    topic=topic, next_offset=first, topic_id=topic_id, generation=generation, rebuilding=True,
                ))
            else:
                checkpoint.next_offset, checkpoint.topic_id = first, topic_id
                checkpoint.generation, checkpoint.rebuilding = generation, True
            await session.commit()
            return generation

    async def save(
        self, use_case_id: str, topic: str, chunk: Chunk, start: int, position: int, generation: int
    ) -> None:
        """Apply a chunk and move the position in one transaction.

        Raises:
            PositionMoved: The saved position is no longer *start*; nothing was applied.
        """
        async with self.session_factory() as session:
            await self._apply(session, use_case_id, chunk, generation)
            moved = await session.execute(
                update(StateCheckpointORM)
                .where(StateCheckpointORM.topic == topic, StateCheckpointORM.next_offset == start)
                .values(next_offset=position)
            )
            if moved.rowcount != 1:
                await session.rollback()
                raise PositionMoved(f"another reader moved the position of {topic}")
            if chunk:
                await derive_projects(session, use_case_id)
            await session.commit()

    async def sweep(self, use_case_id: str, topic: str, generation: int) -> None:
        """End a rebuild: delete what the topic no longer holds."""
        async with self.session_factory() as session:
            for model in (StateNodeORM, StateRelationORM):
                await session.execute(
                    delete(model).where(model.use_case_id == use_case_id, model.generation < generation)
                )
            await session.execute(
                update(StateCheckpointORM).where(StateCheckpointORM.topic == topic).values(rebuilding=False)
            )
            await derive_projects(session, use_case_id)
            await session.commit()

    async def forget(self, use_case_id: str) -> None:
        """Delete everything of a use case that was deleted."""
        async with self.session_factory() as session:
            for model in (StateNodeORM, StateRelationORM):
                await session.execute(delete(model).where(model.use_case_id == use_case_id))
            await session.execute(delete(StateCheckpointORM).where(StateCheckpointORM.topic == state_topic(use_case_id)))
            await delete_projects_of(session, use_case_id)
            await session.commit()

    @staticmethod
    async def _apply(session, use_case_id: str, chunk: Chunk, generation: int) -> None:
        kept_nodes: List[dict] = []
        dropped_nodes: List[str] = []
        relations: List[dict] = []
        dropped_relations: List[Tuple[str, str, str]] = []

        for key, entry in chunk.items():
            if isinstance(entry, NodeEntry):
                if entry.active and is_kept(entry.classification):
                    kept_nodes.append({
                        "use_case_id": use_case_id, "node_id": entry.node_id,
                        "classification": entry.classification, "values": entry.values,
                        "generation": generation,
                    })
                else:
                    dropped_nodes.append(entry.node_id)
            elif isinstance(entry, RelationEntry):
                relations.append({
                    "use_case_id": use_case_id, "subject_id": entry.subject, "predicate": entry.predicate,
                    "object_id": entry.object, "generation": generation,
                })
            else:
                parts = key_parts(key)
                if parts[0] == "node":
                    dropped_nodes.append(parts[1])
                else:
                    dropped_relations.append((parts[1], parts[2], parts[3]))

        for block in _blocks(dropped_nodes):
            await session.execute(delete(StateNodeORM).where(
                StateNodeORM.use_case_id == use_case_id, StateNodeORM.node_id.in_(block)
            ))
        for block in _blocks(kept_nodes):
            statement = _insert(session, StateNodeORM)
            await session.execute(statement.values(block).on_conflict_do_update(
                index_elements=["use_case_id", "node_id"],
                set_={
                    "classification": statement.excluded.classification,
                    "values": statement.excluded["values"],
                    "generation": statement.excluded.generation,
                },
            ))
        if dropped_relations:
            table = StateRelationORM.__table__
            await session.execute(
                table.delete().where(and_(
                    table.c.use_case_id == use_case_id,
                    table.c.subject_id == bindparam("s"),
                    table.c.predicate == bindparam("p"),
                    table.c.object_id == bindparam("o"),
                )),
                [{"s": s, "p": p, "o": o} for s, p, o in dropped_relations],
            )
        for block in _blocks(relations):
            statement = _insert(session, StateRelationORM)
            await session.execute(statement.values(block).on_conflict_do_update(
                index_elements=["use_case_id", "subject_id", "predicate", "object_id"],
                set_={"generation": statement.excluded.generation},
            ))


def _blocks(items: list) -> Iterable[list]:
    for start in range(0, len(items), _BLOCK):
        yield items[start:start + _BLOCK]


async def derive_projects(session, use_case_id: str) -> None:
    """Derive the building list of a use case from its state rows.

    Every active building is listed. Its portfolio is noted when a relation joins
    the two, in either direction; of several, the first by id.
    """
    nodes = (await session.execute(
        select(StateNodeORM).where(StateNodeORM.use_case_id == use_case_id)
    )).scalars().all()
    buildings = {node.node_id: node for node in nodes if _is(node.classification, BUILDING_CLASSIFICATION)}
    portfolios = {node.node_id for node in nodes if _is(node.classification, PORTFOLIO_CLASSIFICATION)}

    neighbours: Dict[str, set] = {building: set() for building in buildings}
    ids = list(buildings)
    for block in _blocks(ids):
        rows = await session.execute(
            select(StateRelationORM.subject_id, StateRelationORM.object_id).where(
                StateRelationORM.use_case_id == use_case_id,
                or_(StateRelationORM.subject_id.in_(block), StateRelationORM.object_id.in_(block)),
            )
        )
        for subject, obj in rows:
            if subject in neighbours:
                neighbours[subject].add(obj)
            if obj in neighbours:
                neighbours[obj].add(subject)

    projects = []
    for building_id, building in buildings.items():
        found = sorted(neighbours[building_id] & portfolios)
        values = building.values or {}
        projects.append(ProjectCreate(
            use_case_id=use_case_id,
            portfolio_node_id=found[0] if found else None,
            # The code is what the user picks by; without one, the GUID, which is unique.
            project_code=values.get(BUILDING_CODE_PROPERTY) or building_id,
            building_name=values.get(BUILDING_NAME_PROPERTY) or UNNAMED_BUILDING,
            building_classification=building.classification,
            building_node_id=building_id,
        ))

    await replace_projects(session, use_case_id, projects)


# -- the broker ----------------------------------------------------------------

class TopicMissing(Exception):
    """The state topic does not exist (yet)."""


@dataclass(frozen=True)
class TopicInfo:
    topic_id: str
    #: ``delete.retention.ms``, or ``None`` when it cannot be read.
    delete_retention_ms: Optional[int]


def describe_topic(kafka: kafka_settings.KafkaSettings, topic: str, logger: logging.Logger) -> TopicInfo:
    """The topic id and ``delete.retention.ms``, asked once when a reader starts the topic.

    confluent-kafka for Python has no admin API on a consumer's connection, so a
    short-lived admin client asks before the consumer fetches.
    """
    admin = AdminClient(kafka.login())
    try:
        description = admin.describe_topics(TopicCollection([topic]))[topic].result(timeout=30)
    except KafkaException as exception:
        if exception.args[0].code() in GONE:
            raise TopicMissing(str(exception)) from exception
        raise

    retention = None
    try:
        configs = admin.describe_configs([ConfigResource(ResourceType.TOPIC, topic)])
        retention = int(next(iter(configs.values())).result(timeout=30)["delete.retention.ms"].value)
    except Exception as exception:  # noqa: BLE001 - the check is skipped, not the read
        logger.warning("Could not read delete.retention.ms of %s, the age check is skipped: %s", topic, exception)

    return TopicInfo(str(description.topic_id), retention)


def watcher_config(kafka: kafka_settings.KafkaSettings) -> dict:
    """The settings of the consumer that follows which state topics are visible.

    A group of its own per process: in a shared group, two instances of the service
    would split the topics between them. Nothing is committed, so the broker drops
    the group once the consumer leaves.
    """
    return {
        **kafka.login(),
        "group.id": kafka.group(f"state-topics.{uuid.uuid4().hex[:12]}"),
        "client.id": kafka.group("state-topics"),
        "enable.auto.commit": False,
        # Eager: every assignment names all matching topics.
        "partition.assignment.strategy": "range",
        "topic.metadata.refresh.interval.ms": 30000,
    }


class _TopicGone(Exception):
    """librdkafka reported the topic as deleted."""


class GraphStateReader:
    """Reads the state topic of every visible use case, one reader per use case."""

    #: The longest pause before a reader tries again.
    MAX_BACKOFF_S = 60.0

    #: How many messages one fetch hands over at most; also the chunk size.
    BATCH_SIZE = 2000

    def __init__(
        self,
        kafka: kafka_settings.KafkaSettings,
        logger: logging.Logger,
        store: StateStore,
        use_cases,
        consumer_factory: Callable[[dict], Consumer] = Consumer,
        describe: Callable[..., TopicInfo] = describe_topic,
        watcher_factory: Callable[[dict], Consumer] = Consumer,
    ):
        self.kafka = kafka
        self.logger = logger
        self.store = store
        self.use_cases = use_cases
        self._consumer_factory = consumer_factory
        self._describe = describe
        self._watcher_factory = watcher_factory
        self._visible: Set[str] = set()
        self._tasks: Dict[str, asyncio.Task] = {}
        self.last_errors: Dict[str, str] = {}

    async def consume(self) -> None:
        """Follow the use cases and the visible state topics until cancelled."""
        self.use_cases.upserted.append(self._start)
        self.use_cases.deleted.append(self._deleted)
        try:
            await self._watch()
        finally:
            for task in self._tasks.values():
                task.cancel()
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    def _start(self, use_case_id: str) -> None:
        if use_case_id not in self._visible or self.use_cases.name_of(use_case_id) is None:
            return
        if use_case_id not in self._tasks:
            self._tasks[use_case_id] = asyncio.get_running_loop().create_task(self._follow(use_case_id))

    def _deleted(self, use_case_id: str) -> None:
        self._stop(use_case_id, forget=True)

    def set_visible(self, use_case_ids: Set[str]) -> None:
        """The use cases whose state topic this app sees now."""
        hidden = self._visible - use_case_ids
        self._visible = set(use_case_ids)
        for use_case_id in hidden:
            self._stop(use_case_id)
        for use_case_id in self._visible:
            self._start(use_case_id)

    def _stop(self, use_case_id: str, forget: bool = False) -> None:
        """Stop the reader of a use case; *forget* also deletes its rows and position."""
        task = self._tasks.pop(use_case_id, None)
        if task is None and not forget:
            return

        async def stop():
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            if forget:
                await self.store.forget(use_case_id)
                self.logger.info("Use case %s deleted; its buildings are gone from the list.", use_case_id)
            else:
                self.logger.info(
                    "The app is no longer assigned to use case %s; its buildings are hidden and "
                    "kept until it is assigned again or deleted.", use_case_id,
                )

        asyncio.get_running_loop().create_task(stop())

    async def _watch(self) -> None:
        """Follow which state topics are visible, restarting with a growing delay."""
        delay = 1.0
        while True:
            started = time.monotonic()
            try:
                await self.watch()
            except asyncio.CancelledError:
                raise
            except Exception as exception:  # noqa: BLE001 - every failure restarts the watcher
                self.logger.warning("Following the state topics restarts in %ss: %s", delay, exception)
            if time.monotonic() - started > self.MAX_BACKOFF_S:
                delay = 1.0
            await asyncio.sleep(delay)
            delay = min(delay * 2, self.MAX_BACKOFF_S)

    async def watch(self) -> None:
        """Subscribe to the state topics; every assignment names the visible ones."""
        loop = asyncio.get_running_loop()
        connection = KafkaConnectionLog(self.logger, self.kafka.group("state-topics"))
        consumer = self._watcher_factory({**watcher_config(self.kafka), **connection.settings()})

        def on_assign(consumer, partitions):
            connection.reachable()
            # Taken and paused at once: only the topic names are wanted, never the data.
            consumer.assign(partitions)
            consumer.pause(partitions)
            visible = {use_case_of_state_topic(partition.topic) for partition in partitions} - {None}
            loop.call_soon_threadsafe(self.set_visible, visible)

        try:
            consumer.subscribe([STATE_TOPIC_PATTERN], on_assign=on_assign)
            while True:
                for message in await asyncio.to_thread(consumer.consume, 1, 1.0):
                    error = message.error()
                    if error is not None and error.fatal():
                        raise KafkaException(error)
                    if error is not None:
                        # librdkafka retries on its own; nothing to restart.
                        self.logger.debug("Following the state topics: %s", error)
        finally:
            await asyncio.to_thread(consumer.close)

    async def _follow(self, use_case_id: str) -> None:
        """Read one use case's topic, restarting with a growing delay."""
        delay = 1.0
        while True:
            started = time.monotonic()
            try:
                await self.read(use_case_id)
                delay = 1.0
            except asyncio.CancelledError:
                raise
            except TopicMissing:
                self.logger.debug("The state topic of %s is missing; looking again in %ss.", use_case_id, delay)
            except Exception as exception:  # noqa: BLE001 - every failure restarts the reader
                self.last_errors[use_case_id] = str(exception)
                self.logger.warning("Reader of use case %s restarts in %ss: %s", use_case_id, delay, exception)
            if time.monotonic() - started > self.MAX_BACKOFF_S:
                delay = 1.0
            await asyncio.sleep(delay)
            delay = min(delay * 2, self.MAX_BACKOFF_S)

    async def read(self, use_case_id: str) -> None:
        """Read one topic until it is deleted or a failure ends the read."""
        topic = state_topic(use_case_id)
        gone = []

        connection = KafkaConnectionLog(self.logger, f"{self.kafka.group('state')} {use_case_id}")

        def on_error(error):
            if error.code() in GONE:
                gone.append(error)  # a deleted topic is reported only here
            else:
                connection.on_error(error)

        consumer = self._consumer_factory({
            **kafka_settings.reader_config(self.kafka, "state", show_position=True),
            **connection.settings(),
            "error_cb": on_error,
        })
        try:
            position, generation, rebuilding = await self._start_reading(consumer, use_case_id, topic)
            consumer.assign([TopicPartition(topic, 0, position)])
            saved, chunk, read_any = position, {}, False

            while not gone:
                messages = await asyncio.to_thread(consumer.consume, self.BATCH_SIZE, 1.0)
                if messages:
                    connection.reachable()
                for message in messages:
                    error = message.error()
                    if error is None:
                        read_any = True
                        position = message.offset() + 1
                        self._take(chunk, topic, message)
                        continue
                    if error.code() != KafkaError._PARTITION_EOF:
                        raise KafkaException(error)

                    # The end of the committed data: everything read is complete.
                    position = message.offset()
                    if position != saved:
                        await self.store.save(use_case_id, topic, chunk, saved, position, generation)
                        saved, chunk = position, {}
                        self._show(consumer, topic, saved)
                    if rebuilding:
                        if not read_any and await self.store.has_data(use_case_id):
                            continue  # an empty topic never replaces data
                        await self.store.sweep(use_case_id, topic, generation)
                        rebuilding = False
                        self.logger.info("Read the state of use case %s.", use_case_id)
                    self.last_errors.pop(use_case_id, None)

                if position != saved:
                    await self.store.save(use_case_id, topic, chunk, saved, position, generation)
                    saved, chunk = position, {}
                    self._show(consumer, topic, saved)
        finally:
            await asyncio.to_thread(consumer.close)

    def _show(self, consumer, topic: str, position: int) -> None:
        """Hands the saved position to the broker for display; the saved one in the database decides."""
        try:
            consumer.store_offsets(offsets=[TopicPartition(topic, 0, position)])
        except KafkaException as error:
            self.logger.debug("Position of %s not handed to the broker: %s", topic, error)

    async def _start_reading(self, consumer, use_case_id: str, topic: str) -> Tuple[int, int, bool]:
        """Resume at the saved position, or rebuild from the first offset."""
        info = await asyncio.to_thread(self._describe, self.kafka, topic, self.logger)
        first, end = await asyncio.to_thread(consumer.get_watermark_offsets, TopicPartition(topic, 0), 10)
        checkpoint = await self.store.checkpoint(topic)

        if checkpoint is not None and checkpoint.topic_id == info.topic_id and first <= checkpoint.next_offset <= end:
            if checkpoint.rebuilding:
                return checkpoint.next_offset, checkpoint.generation, True
            if not await asyncio.to_thread(self._older_than_retention, consumer, topic, checkpoint.next_offset, end, info):
                return checkpoint.next_offset, checkpoint.generation, False

        generation = await self.store.begin_rebuild(use_case_id, topic, first, info.topic_id)
        self.logger.info("Reading the state of use case %s from its first offset (generation %d).", use_case_id, generation)
        return first, generation, True

    @staticmethod
    def _older_than_retention(consumer, topic: str, position: int, end: int, info: TopicInfo) -> bool:
        """Whether unread messages are older than ``delete.retention.ms``: tombstones may be gone."""
        if position == end or info.delete_retention_ms is None:
            return False
        since = int(time.time() * 1000) - info.delete_retention_ms
        newer = consumer.offsets_for_times([TopicPartition(topic, 0, since)], timeout=10)[0].offset
        return newer < 0 or position < newer

    def _take(self, chunk: Chunk, topic: str, message) -> None:
        key = (message.key() or b"").decode("utf-8", errors="replace")
        ce_type = ""
        for name, value in message.headers() or []:
            if name == "ce_type" and value is not None:
                ce_type = value.decode("utf-8", errors="replace")
        try:
            take(chunk, key, ce_type, message.value())
        except (ValueError, AttributeError, TypeError) as exception:
            self.logger.error("Skipping %s @%s (%s, key %s): %s", topic, message.offset(), ce_type, key, exception)
