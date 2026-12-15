# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""Tests for writing snapshot batches into the inbox, as the contract asks."""
import json
import logging

import pytest
from confluent_kafka import KafkaError, KafkaException

from src.graph_writer import GraphDeliveryError, GraphWriter, NodeUpserted, RelationUpserted

from tests.conftest import KAFKA

USE_CASE = "3FA85F64-5717-4562-B3FC-2C963F66AFA6"


class FakeProducer:
    def __init__(self, config):
        self.config = config
        self.calls = []
        self.messages = []
        self.commit_error = None

    def init_transactions(self, timeout):
        self.calls.append("init")

    def begin_transaction(self):
        self.calls.append("begin")

    def produce(self, topic, key, value, headers):
        self.messages.append((topic, key.decode(), json.loads(value), dict(headers)))

    def poll(self, timeout):
        return 0

    def commit_transaction(self, timeout):
        if self.commit_error:
            raise KafkaException(self.commit_error)
        self.calls.append("commit")

    def abort_transaction(self, timeout=None):
        self.calls.append("abort")


@pytest.fixture
def created():
    return []


@pytest.fixture
def writer(created):
    def factory(config):
        producer = FakeProducer(config)
        created.append(producer)
        return producer

    return GraphWriter(KAFKA, logging.getLogger("test"), producer_factory=factory)


def send(writer):
    return writer.send_snapshot(
        USE_CASE,
        "upload-1",
        [NodeUpserted("n1", "https://x/Wall", {"https://x/Wall/Name": "W1", "https://x/Wall/Height": None})],
        [RelationUpserted("n0", "https://x/hasPart", "n1")],
    )


def test_writes_one_transaction_into_the_inbox_closed_by_batch_completed(writer, created):
    batch_id = send(writer)

    [producer] = created
    assert producer.calls == ["init", "begin", "commit"]
    assert producer.config["transactional.id"] == "app-ifc-importer.import"
    assert producer.config["allow.auto.create.topics"] is False
    topics = {topic for topic, *_ in producer.messages}
    assert topics == {"ekkodale.gaeco.graph.inbox.app-ifc-importer"}
    types = [headers["ce_type"] for *_, headers in producer.messages]
    assert types == [b"NodeUpserted", b"RelationUpserted", b"BatchCompleted"]
    assert all(body["BatchId"] == batch_id for _, _, body, _ in producer.messages)
    assert producer.messages[-1][2]["Mode"] == "Snapshot"


def test_follows_the_message_format(writer, created):
    send(writer)

    [producer] = created
    _topic, key, node, headers = producer.messages[0]
    assert key == "upload-1"
    assert headers["ce_specversion"] == b"1.0"
    assert headers["ce_source"] == b"app-ifc-importer"
    assert headers["content-type"] == b"application/json"
    assert headers["ce_time"].endswith(b"Z")
    assert node["UseCaseId"] == USE_CASE.lower()
    assert node["Source"] == "upload-1"
    assert "Actor" not in node  # null properties are left out ...
    assert node["Values"]["https://x/Wall/Height"] is None  # ... but not inside Values


def test_reuses_the_producer(writer, created):
    send(writer)
    send(writer)

    assert len(created) == 1
    assert created[0].calls.count("init") == 1


def test_an_abortable_commit_aborts_and_fails(writer, created):
    send(writer)
    error = KafkaError(KafkaError._STATE, "abort", txn_requires_abort=True)
    created[0].commit_error = error

    with pytest.raises(GraphDeliveryError) as failure:
        send(writer)

    assert not failure.value.may_be_committed
    assert created[0].calls[-1] == "abort"


def test_a_fatal_commit_leaves_the_outcome_open_and_rebuilds_the_producer(writer, created):
    send(writer)
    created[0].commit_error = KafkaError(KafkaError._FENCED, "fenced", fatal=True)

    with pytest.raises(GraphDeliveryError) as failure:
        send(writer)

    assert failure.value.may_be_committed
    send(writer)
    assert len(created) == 2


def test_refuses_a_batch_without_use_case(writer):
    with pytest.raises(ValueError):
        writer.send_snapshot("", "upload-1", [], [])
