# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""Tests for archiving published IFC models and announcing them.

The order is the promise: a version is announced before the one it replaces is
dropped, and a version that could not be announced is not left behind.
"""
import json
import logging

import pytest
from confluent_kafka import KafkaError

from src.ifc_file_archive import IfcFileArchive, IfcFileArchiveError, archive_bucket_name, ensure_topic

BUCKET = "ifc-files"
UPLOAD = "upload-1"
PREFIX = f"uc-1/building-1/{UPLOAD}/"


class FakeS3:
    """The few calls of the boto3 S3 client the archive makes."""

    def __init__(self):
        self.objects = {}  # (bucket, key) -> source
        self.fail_copy = False

    def copy_object(self, Bucket, Key, CopySource, **conditions):  # noqa: N803 - boto3 names
        if self.fail_copy:
            raise RuntimeError("copy failed")
        self.objects[(Bucket, Key)] = (CopySource["Bucket"], CopySource["Key"])
        return {"CopyObjectResult": {"ETag": '"abc"'}}

    def get_paginator(self, operation):
        assert operation == "list_objects_v2"
        objects = self.objects

        class Paginator:
            def paginate(self, Bucket, Prefix):  # noqa: N803 - boto3 names
                keys = [k for (b, k) in objects if b == Bucket and k.startswith(Prefix)]
                return [{"Contents": [{"Key": k} for k in keys]}] if keys else [{}]

        return Paginator()

    def delete_object(self, Bucket, Key):  # noqa: N803 - boto3 names
        self.objects.pop((Bucket, Key), None)


class FakeProducer:
    def __init__(self):
        self.sent = []
        self.error = None
        self.undelivered = 0

    def produce(self, topic, key, value, headers, on_delivery):
        self.sent.append((topic, key.decode(), None if value is None else json.loads(value), dict(headers)))
        on_delivery(self.error, None)

    def flush(self, timeout):
        return self.undelivered


@pytest.fixture
def s3():
    return FakeS3()


@pytest.fixture
def producer():
    return FakeProducer()


@pytest.fixture
def archive(s3, producer):
    return IfcFileArchive(s3, BUCKET, lambda: producer, logging.getLogger("test"))


async def publish(archive, name="model.ifc", etag=None):
    return await archive.publish(
        import_source_id=UPLOAD,
        use_case_id="uc-1",
        building_node_id="building-1",
        project_code="HQ",
        trade="ARC",
        file_name=name,
        source_bucket="ifc-temp",
        source_key=name,
        source_etag=etag,
    )


async def test_publish_copies_the_model_and_announces_it(archive, s3, producer):
    archived = await publish(archive)

    assert archived.bucket == BUCKET
    assert archived.object_key.startswith(PREFIX)
    assert s3.objects[(BUCKET, archived.object_key)] == ("ifc-temp", "model.ifc")
    topic, key, event, headers = producer.sent[0]
    assert topic == IfcFileArchive.TOPIC
    assert key == UPLOAD
    assert headers["ce_type"] == b"IfcFileUpserted"
    assert headers["ce_specversion"] == b"1.0"
    assert headers["ce_source"] == b"app-ifc-importer"
    assert headers["content-type"] == b"application/json"
    assert event["ImportSourceId"] == UPLOAD
    assert event["BuildingNodeId"] == "building-1"
    assert event["UseCaseId"] == "uc-1"
    assert (event["Bucket"], event["ObjectKey"], event["Etag"]) == (
        BUCKET,
        archived.object_key,
        "abc",
    )


async def test_replacement_drops_the_previous_version_after_announcing(archive, s3, producer):
    first = await publish(archive)
    second = await publish(archive, "model-v2.ifc")

    assert first.object_key != second.object_key
    assert list(s3.objects) == [(BUCKET, second.object_key)]
    assert [s[2]["ObjectKey"] for s in producer.sent] == [first.object_key, second.object_key]


async def test_unconfirmed_announcement_keeps_the_previous_version(archive, s3, producer):
    first = await publish(archive)
    producer.error = KafkaError(KafkaError._TRANSPORT, "broker down")

    with pytest.raises(IfcFileArchiveError):
        await publish(archive, "model-v2.ifc")

    assert list(s3.objects) == [(BUCKET, first.object_key)]


def test_the_producer_is_created_on_first_use(s3, producer):
    created = []
    IfcFileArchive(s3, BUCKET, lambda: created.append(producer) or producer, logging.getLogger("test"))

    assert created == []


async def test_a_fatal_producer_is_replaced_and_the_message_sent_again(s3):
    # A first start: the producer id is refused until the app's ACLs are granted.
    broken, working = FakeProducer(), FakeProducer()
    broken.error = KafkaError(KafkaError.CLUSTER_AUTHORIZATION_FAILED, "no ACLs yet", fatal=True)
    producers = iter([broken, working])
    archive = IfcFileArchive(s3, BUCKET, lambda: next(producers), logging.getLogger("test"))

    await publish(archive)

    assert len(working.sent) == 1
    await publish(archive, "model-v2.ifc")
    assert len(working.sent) == 2


async def test_a_producer_that_keeps_failing_fatally_is_reported(s3):
    def failing():
        producer = FakeProducer()
        producer.error = KafkaError(KafkaError._FATAL, "fatal")
        return producer

    archive = IfcFileArchive(s3, BUCKET, failing, logging.getLogger("test"))

    with pytest.raises(IfcFileArchiveError):
        await publish(archive)


async def test_undelivered_message_counts_as_failure_but_keeps_the_object(archive, s3, producer):
    producer.undelivered = 1

    with pytest.raises(IfcFileArchiveError):
        await publish(archive)

    assert len(s3.objects) == 1


async def test_a_timed_out_announcement_keeps_the_object_it_may_name(archive, s3, producer):
    # Timed out while in flight: the broker may have the message (possibly persisted).
    producer.error = KafkaError(KafkaError._MSG_TIMED_OUT)

    with pytest.raises(IfcFileArchiveError) as raised:
        await publish(archive)

    assert raised.value.may_be_delivered
    assert len(s3.objects) == 1


async def test_a_version_stored_meanwhile_is_not_dropped(archive, s3, producer):
    # Another publish of the same upload stores its version while this one copies.
    meanwhile = f"{PREFIX}concurrent.ifc"
    copy = s3.copy_object

    def copy_while_another_publish_runs(**request):
        s3.objects[(BUCKET, meanwhile)] = ("ifc-temp", "other.ifc")
        return copy(**request)

    s3.copy_object = copy_while_another_publish_runs
    archived = await publish(archive)

    assert set(s3.objects) == {(BUCKET, meanwhile), (BUCKET, archived.object_key)}


async def test_the_copy_is_tied_to_the_parsed_object(archive, s3):
    conditions = []
    copy = s3.copy_object

    def record(**request):
        conditions.append(request.get("CopySourceIfMatch"))
        return copy(**request)

    s3.copy_object = record
    await publish(archive, etag="etag-1")

    assert conditions == ["etag-1"]


async def test_a_failed_listing_does_not_fail_the_publish(archive, s3, producer):
    def fail(*_args, **_kwargs):
        raise RuntimeError("listing failed")

    s3.get_paginator = fail
    archived = await publish(archive)

    assert producer.sent[0][2]["ObjectKey"] == archived.object_key


def test_a_message_gives_up_before_the_flush_does():
    assert IfcFileArchive.MESSAGE_TIMEOUT_MS < IfcFileArchive.FLUSH_TIMEOUT_S * 1000


async def test_failed_copy_announces_nothing(archive, s3, producer):
    s3.fail_copy = True

    with pytest.raises(IfcFileArchiveError):
        await publish(archive)

    assert producer.sent == []


async def test_withdraw_writes_a_tombstone_and_drops_every_version(archive, s3, producer):
    await publish(archive)

    await archive.withdraw(import_source_id=UPLOAD, use_case_id="uc-1", building_node_id="building-1")

    assert s3.objects == {}
    topic, key, event, headers = producer.sent[-1]
    assert headers["ce_type"] == b"IfcFileDeleted"
    assert "content-type" not in headers
    assert (key, event) == (UPLOAD, None)


async def test_unannounced_withdrawal_keeps_the_objects(archive, s3, producer):
    archived = await publish(archive)
    producer.error = KafkaError(KafkaError._TRANSPORT, "broker down")

    with pytest.raises(IfcFileArchiveError):
        await archive.withdraw(
            import_source_id=UPLOAD, use_case_id="uc-1", building_node_id="building-1"
        )

    assert list(s3.objects) == [(BUCKET, archived.object_key)]


def test_bucket_name_defaults_to_ifc_files():
    assert archive_bucket_name(None) == "ifc-files"
    assert archive_bucket_name("  ") == "ifc-files"
    assert archive_bucket_name("models") == "models"


async def test_latest_names_the_stored_version(archive, s3):
    archived = await publish(archive)

    latest = await archive.latest(
        import_source_id=UPLOAD, use_case_id="uc-1", building_node_id="building-1"
    )

    assert latest.object_key == archived.object_key


async def test_latest_is_none_without_a_stored_version(archive):
    assert await archive.latest(
        import_source_id=UPLOAD, use_case_id="uc-1", building_node_id="building-1"
    ) is None


class FakeAdmin:
    def __init__(self, exists):
        self.exists = exists
        self.created = []
        self.altered = []

    def create_topics(self, topics):
        from concurrent.futures import Future
        from confluent_kafka import KafkaException

        future = Future()
        if self.exists:
            future.set_exception(KafkaException(KafkaError(KafkaError.TOPIC_ALREADY_EXISTS)))
        else:
            self.created.extend(topics)
            future.set_result(None)
        return {topics[0].topic: future}

    def incremental_alter_configs(self, resources):
        from concurrent.futures import Future

        self.altered.extend(resources)
        future = Future()
        future.set_result(None)
        return {resources[0]: future}


def test_creates_the_file_topic_compacted_with_one_partition():
    admin = FakeAdmin(exists=False)

    assert ensure_topic(admin, logging.getLogger("test")) is True
    [topic] = admin.created
    assert (topic.topic, topic.num_partitions) == ("ekkodale.gaeco.app-ifc-importer.public.files", 1)
    assert topic.config["cleanup.policy"] == "compact"


def test_corrects_the_settings_of_an_existing_topic():
    admin = FakeAdmin(exists=True)

    assert ensure_topic(admin, logging.getLogger("test")) is False
    assert len(admin.altered) == 1


FIELDS = dict(
    import_source_id=UPLOAD,
    use_case_id="uc-1",
    building_node_id="building-1",
    project_code="HQ",
    trade="ARC",
    file_name="model.ifc",
)


async def test_announce_latest_takes_a_version_stored_while_it_waited(archive, s3, producer):
    s3.objects[(BUCKET, PREFIX + "1")] = ("ifc-temp", "model.ifc")
    producer.error = KafkaError(KafkaError._TRANSPORT, "broker down")

    async def sleep(_pause):
        producer.error = None
        s3.objects[(BUCKET, PREFIX + "2")] = ("ifc-temp", "model-v2.ifc")

    assert await archive.announce_latest(sleep=sleep, **FIELDS)

    assert producer.sent[-1][2]["ObjectKey"] == PREFIX + "2"
    assert list(s3.objects) == [(BUCKET, PREFIX + "2")]


async def test_announce_latest_skips_an_upload_deleted_while_it_waited(archive, s3, producer):
    s3.objects[(BUCKET, PREFIX + "1")] = ("ifc-temp", "model.ifc")
    producer.error = KafkaError(KafkaError._TRANSPORT, "broker down")

    async def sleep(_pause):
        producer.error = None
        s3.objects.clear()

    assert not await archive.announce_latest(sleep=sleep, **FIELDS)

    assert len(producer.sent) == 1
