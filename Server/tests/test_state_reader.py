# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""Tests for reading the state topics into the building list.

Run against SQLite: what matters is what the tables hold after a chunk, a
tombstone, a rebuild and a second reader, and that the reader resumes or rebuilds
when the contract says so.
"""
import asyncio
import json
import logging

import pytest
from confluent_kafka import KafkaError, TopicPartition
from sqlalchemy import select

from src.features.project.crud import get_projects
from src.features.projection.models import StateCheckpointORM, StateNodeORM
from src.state_reader import (
    BUILDING_CLASSIFICATION,
    BUILDING_CODE_PROPERTY,
    BUILDING_NAME_PROPERTY,
    PORTFOLIO_CLASSIFICATION,
    STATE_TOPIC_PATTERN,
    GraphStateReader,
    PositionMoved,
    StateStore,
    TopicInfo,
    state_topic,
    take,
)
from src.usecase_consumer import UseCases

from tests.conftest import KAFKA

USE_CASE = "3fa85f64-5717-4562-b3fc-2c963f66afa6"
TOPIC = state_topic(USE_CASE)
PART_OF = "https://ibpdi.org/ontology/2.0/hasBuilding"


def node(node_id, classification, status="Active", **values):
    return (f"node/{node_id}", "NodeUpserted", json.dumps({
        "NodeId": node_id, "Classification": classification, "Version": 1, "Status": status,
        "Values": values, "CausedBy": "b",
    }).encode())


def relation(subject, predicate, obj):
    from urllib.parse import quote
    return (f"rel/{subject}/{quote(predicate, safe='')}/{obj}", "RelationUpserted", json.dumps({
        "Subject": subject, "Predicate": predicate, "Object": obj, "Version": 1, "CausedBy": "b",
    }).encode())


def tombstone(key):
    return (key, "NodeDeleted", None)


def building(node_id="b1", code="B-1", name="Main"):
    return node(node_id, BUILDING_CLASSIFICATION, **{BUILDING_CODE_PROPERTY: code, BUILDING_NAME_PROPERTY: name})


def chunk_of(*messages):
    chunk = {}
    for key, ce_type, value in messages:
        take(chunk, key, ce_type, value)
    return chunk


@pytest.fixture
def store(sessions):
    return StateStore(sessions)


async def save(store, *messages, start=None, position=None, generation=1):
    checkpoint = await store.checkpoint(TOPIC)
    if checkpoint is None:
        await store.begin_rebuild(USE_CASE, TOPIC, 0, "topic-1")
        checkpoint = await store.checkpoint(TOPIC)
    start = checkpoint.next_offset if start is None else start
    await store.save(USE_CASE, TOPIC, chunk_of(*messages), start, position or start + len(messages), generation)


async def listed(sessions):
    async with sessions() as session:
        return [(p.use_case_id, p.building_node_id, p.project_code, p.portfolio_node_id) for p in await get_projects(session)]


class TestTake:
    def test_skips_what_is_for_the_writer_or_newer(self):
        chunk = chunk_of(
            ("batch/x", "BatchApplied", b"{}"),
            ("node/n", "SomethingNew", b"{}"),
            ("batch/x", "BatchDeleted", None),
        )
        assert chunk == {}

    def test_a_node_without_status_is_malformed(self):
        with pytest.raises(ValueError):
            take({}, "node/n", "NodeUpserted", json.dumps({"Classification": "c"}).encode())

    def test_a_body_naming_another_node_is_malformed(self):
        key, ce_type, value = node("n1", BUILDING_CLASSIFICATION)
        with pytest.raises(ValueError):
            take({}, "node/n2", ce_type, value)

    def test_the_last_message_per_key_counts(self):
        chunk = chunk_of(building(), tombstone("node/b1"))
        assert chunk == {"node/b1": None}

    def test_decodes_the_parts_of_a_relation_key(self):
        [entry] = chunk_of(relation("p1", PART_OF, "b1")).values()
        assert (entry.subject, entry.predicate, entry.object) == ("p1", PART_OF, "b1")


class TestBuildingList:
    async def test_a_building_with_a_portfolio_is_listed(self, store, sessions):
        await save(store, building(), node("p1", PORTFOLIO_CLASSIFICATION), relation("p1", PART_OF, "b1"))

        assert await listed(sessions) == [(USE_CASE, "b1", "B-1", "p1")]

    async def test_a_building_without_a_portfolio_is_listed(self, store, sessions):
        await save(store, building())

        assert await listed(sessions) == [(USE_CASE, "b1", "B-1", None)]

    async def test_pieces_in_any_order_and_any_chunk_add_up(self, store, sessions):
        await save(store, relation("p1", PART_OF, "b1"))
        await save(store, building())
        assert await listed(sessions) == [(USE_CASE, "b1", "B-1", None)]

        await save(store, node("p1", PORTFOLIO_CLASSIFICATION))

        assert await listed(sessions) == [(USE_CASE, "b1", "B-1", "p1")]

    async def test_an_archived_building_leaves_the_list(self, store, sessions):
        await save(store, building(), node("p1", PORTFOLIO_CLASSIFICATION), relation("p1", PART_OF, "b1"))

        await save(store, node("b1", BUILDING_CLASSIFICATION, status="Archived"))

        assert await listed(sessions) == []

    async def test_a_tombstoned_relation_takes_the_portfolio_off(self, store, sessions):
        await save(store, building(), node("p1", PORTFOLIO_CLASSIFICATION), relation("p1", PART_OF, "b1"))
        key = relation("p1", PART_OF, "b1")[0]

        await save(store, (key, "RelationDeleted", None))

        assert await listed(sessions) == [(USE_CASE, "b1", "B-1", None)]

    async def test_other_nodes_are_not_kept(self, store, sessions):
        await save(store, node("w1", "https://example.org/Wall"))

        async with sessions() as session:
            assert (await session.execute(select(StateNodeORM))).first() is None


class TestPosition:
    async def test_is_saved_with_the_data(self, store):
        await save(store, building(), position=7)

        assert (await store.checkpoint(TOPIC)).next_offset == 7

    async def test_a_second_reader_cannot_apply_the_same_chunk(self, store, sessions):
        await save(store, building(), position=7)

        with pytest.raises(PositionMoved):
            await save(store, node("p1", PORTFOLIO_CLASSIFICATION), start=0, position=8)

        async with sessions() as session:
            assert await session.get(StateNodeORM, (USE_CASE, "p1")) is None


class TestRebuild:
    async def test_keeps_the_old_rows_until_the_sweep(self, store, sessions):
        await save(store, building(), node("p1", PORTFOLIO_CLASSIFICATION), relation("p1", PART_OF, "b1"))
        await store.sweep(USE_CASE, TOPIC, 1)

        generation = await store.begin_rebuild(USE_CASE, TOPIC, 0, "topic-2")
        await save(store, building("b2", "B-2"), node("p1", PORTFOLIO_CLASSIFICATION), relation("p1", PART_OF, "b2"),
                   generation=generation)
        assert {row[1] for row in await listed(sessions)} == {"b1", "b2"}

        await store.sweep(USE_CASE, TOPIC, generation)

        assert await listed(sessions) == [(USE_CASE, "b2", "B-2", "p1")]
        assert not (await store.checkpoint(TOPIC)).rebuilding

    async def test_forgetting_a_use_case_removes_its_buildings(self, store, sessions):
        await save(store, building(), node("p1", PORTFOLIO_CLASSIFICATION), relation("p1", PART_OF, "b1"))

        await store.forget(USE_CASE)

        assert await listed(sessions) == []
        assert await store.checkpoint(TOPIC) is None


class Message:
    def __init__(self, key=None, ce_type=None, value=None, offset=0, error=None):
        self._key, self._ce_type, self._value, self._offset, self._error = key, ce_type, value, offset, error

    def key(self):
        return self._key.encode() if self._key else None

    def headers(self):
        return [("ce_type", self._ce_type.encode())] if self._ce_type else []

    def value(self):
        return self._value

    def offset(self):
        return self._offset

    def error(self):
        return self._error


class Error:
    def __init__(self, code):
        self._code = code

    def code(self):
        return self._code


class FakeConsumer:
    """Hands over the messages once, then the end of the data, then stops the test."""

    def __init__(self, messages, watermarks):
        self.messages = messages
        self.watermarks = watermarks
        self.assigned = None
        self.stored = None
        self.rounds = 0

    def get_watermark_offsets(self, partition, timeout):
        return self.watermarks

    def assign(self, partitions):
        self.assigned = partitions[0].offset

    def store_offsets(self, offsets):
        self.stored = offsets[0].offset

    def consume(self, count, timeout):
        self.rounds += 1
        if self.rounds == 1:
            batch = [Message(k, t, v, offset=self.assigned + i) for i, (k, t, v) in enumerate(self.messages)]
            return batch + [Message(offset=self.assigned + len(batch), error=Error(KafkaError._PARTITION_EOF))]
        raise asyncio.CancelledError

    def offsets_for_times(self, partitions, timeout):
        return partitions

    def close(self):
        pass


def reader_with(store, consumer, topic_id="topic-1"):
    return GraphStateReader(
        KAFKA, logging.getLogger("test"), store, UseCases(),
        consumer_factory=lambda config: consumer,
        describe=lambda kafka, topic, logger: TopicInfo(topic_id, None),
    )


class TestReader:
    async def test_rebuilds_a_topic_it_has_not_read(self, store, sessions):
        consumer = FakeConsumer([building(), node("p1", PORTFOLIO_CLASSIFICATION), relation("p1", PART_OF, "b1")], (0, 3))

        with pytest.raises(asyncio.CancelledError):
            await reader_with(store, consumer).read(USE_CASE)

        assert consumer.assigned == 0
        assert await listed(sessions) == [(USE_CASE, "b1", "B-1", "p1")]
        checkpoint = await store.checkpoint(TOPIC)
        assert (checkpoint.next_offset, checkpoint.rebuilding) == (3, False)
        assert consumer.stored == 3  # the position the event router shows

    async def test_resumes_where_it_left_off(self, store):
        await save(store, building(), position=3)
        await store.sweep(USE_CASE, TOPIC, 1)
        consumer = FakeConsumer([], (0, 5))

        with pytest.raises(asyncio.CancelledError):
            await reader_with(store, consumer).read(USE_CASE)

        assert consumer.assigned == 3

    async def test_rebuilds_a_recreated_topic(self, store):
        await save(store, building(), position=3)
        await store.sweep(USE_CASE, TOPIC, 1)
        consumer = FakeConsumer([], (0, 5))

        with pytest.raises(asyncio.CancelledError):
            await reader_with(store, consumer, topic_id="topic-2").read(USE_CASE)

        assert consumer.assigned == 0

    async def test_an_empty_topic_does_not_replace_the_data(self, store, sessions):
        await save(store, building(), node("p1", PORTFOLIO_CLASSIFICATION), relation("p1", PART_OF, "b1"))
        await store.sweep(USE_CASE, TOPIC, 1)
        consumer = FakeConsumer([], (0, 0))

        with pytest.raises(asyncio.CancelledError):
            await reader_with(store, consumer, topic_id="topic-2").read(USE_CASE)

        assert len(await listed(sessions)) == 1
        assert (await store.checkpoint(TOPIC)).rebuilding


class FakeWatcher:
    """A pattern subscription that is assigned the given topics, one round each, then stops the test."""

    def __init__(self, *rounds):
        self.rounds = list(rounds)
        self.pattern = None
        self.paused = []

    def subscribe(self, topics, on_assign):
        self.pattern, self.on_assign = topics[0], on_assign

    def assign(self, partitions):
        pass

    def pause(self, partitions):
        self.paused += [partition.topic for partition in partitions]

    def consume(self, count, timeout):
        if not self.rounds:
            raise asyncio.CancelledError
        self.on_assign(self, [TopicPartition(topic, 0) for topic in self.rounds.pop(0)])
        return []

    def close(self):
        pass


def watching_reader(store, watcher, use_case_ids=(USE_CASE,)):
    """A reader whose readers per use case only record that they were started."""
    use_cases = UseCases()
    for use_case_id in use_case_ids:
        use_cases.put(use_case_id, use_case_id)
    reader = GraphStateReader(
        KAFKA, logging.getLogger("test"), store, use_cases, watcher_factory=lambda config: watcher,
    )
    reader.started = []

    async def follow(use_case_id):
        reader.started.append(use_case_id)
        await asyncio.Event().wait()

    reader._follow = follow
    return reader


async def settle():
    """Let the readers and their removal finish."""
    await asyncio.gather(*(asyncio.all_tasks() - {asyncio.current_task()}), return_exceptions=True)


class TestVisibleUseCases:
    async def test_an_unassigned_use_case_is_not_read(self, store):
        watcher = FakeWatcher([])
        reader = watching_reader(store, watcher)

        with pytest.raises(asyncio.CancelledError):
            await reader.watch()
        await settle()

        assert reader.started == []
        assert watcher.pattern == STATE_TOPIC_PATTERN

    async def test_reads_a_use_case_while_its_topic_is_visible(self, store, sessions):
        await save(store, building(), node("p1", PORTFOLIO_CLASSIFICATION), relation("p1", PART_OF, "b1"))
        await store.sweep(USE_CASE, TOPIC, 1)
        watcher = FakeWatcher([TOPIC, "ekkodale.gaeco.graph.public.inbox.current"], [])
        reader = watching_reader(store, watcher)

        with pytest.raises(asyncio.CancelledError):
            await reader.watch()
        await settle()

        assert reader.started == [USE_CASE]
        assert TOPIC in watcher.paused  # nothing fetched, the topics are only named
        assert reader._tasks == {}  # no longer visible: stopped, its rows hidden but kept
        assert await listed(sessions) == [(USE_CASE, "b1", "B-1", "p1")]
        assert (await store.checkpoint(TOPIC)).next_offset == 3

    async def test_resumes_from_its_position_once_visible_again(self, store, sessions, caplog):
        await save(store, building(), position=3)
        await store.sweep(USE_CASE, TOPIC, 1)
        consumers = []
        reader = reader_with(store, None)
        reader._consumer_factory = lambda config: consumers.append(FakeConsumer([], (0, 5))) or consumers[-1]
        reader.use_cases.put(USE_CASE, "Use case")

        with caplog.at_level(logging.INFO):
            reader.set_visible({USE_CASE})
            reader.set_visible(set())
            await settle()
        assert [r.message for r in caplog.records if "kept until" in r.message] == [
            f"The app is no longer assigned to use case {USE_CASE}; its buildings are hidden "
            "and kept until it is assigned again or deleted."
        ]
        assert len(await listed(sessions)) == 1

        reader.set_visible({USE_CASE})
        await settle()

        assert consumers[-1].assigned == 3

    async def test_a_deleted_use_case_loses_its_rows_even_while_hidden(self, store, sessions):
        await save(store, building())
        reader = watching_reader(store, FakeWatcher())
        reader.use_cases.deleted.append(reader._deleted)
        reader.set_visible({USE_CASE})
        reader.set_visible(set())
        await settle()

        reader.use_cases.remove(USE_CASE)
        await settle()

        assert await listed(sessions) == []
        assert await store.checkpoint(TOPIC) is None
