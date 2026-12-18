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
# IFC File Archive
###############################################################################
"""Keeps the published IFC model and tells the platform where it is.

The graph carries the elements, their properties and relations - not their geometry.
A consumer that needs the shapes (RoomBooking draws floor plans, IFClite shows
the model) reads the file itself. So once a publish went through, the file is
copied to a bucket of its own and announced on this app's public topic
:data:`TOPIC`, ``ekkodale.gaeco.app-ifc-importer.public.files``.

The topic follows the rules of the platform's service topics (core-event-router
``docs/developer/06-contract.md``, sections 3 and 4): one partition, compacted, one key per upload
(its id) holding the full state of the upload's file, ``IfcFileUpserted`` with the
CloudEvents headers, and a tombstone (``IfcFileDeleted``) once the upload is removed.
This service creates the topic with those settings and corrects them at start. The
body is described in ``docs/developer/06-ifc-file-topic.md``.

Only the latest version of an upload is kept. Every version gets a key of its own,
and the one before is removed only after the message of its successor was
confirmed, so the latest message of every key names an object that exists.

Every upload also has a file reference in the graph (:mod:`src.file_reference`) that
names the archived version. The publish therefore goes in three steps - :meth:`store`
the copy, deliver the graph with the reference to it, :meth:`announce` it with the
GUID of that reference (``FileNodeId``) - and :meth:`publish` remains for a caller that
has nothing to deliver in between.
"""
import asyncio
import json
import logging
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Optional

from confluent_kafka import KafkaError, KafkaException, Producer
from confluent_kafka.admin import AdminClient, AlterConfigOpType, ConfigEntry, ConfigResource, NewTopic, ResourceType

from src.file_reference import IFC_MEDIA_TYPE


@dataclass(frozen=True)
class ArchivedFile:
    """Where a published model was put, as announced."""

    bucket: str
    object_key: str
    etag: str
    #: The versions of the upload stored before this one, listed before the copy: a
    #: publish of the same upload running at the same time must not drop the version
    #: that one is announcing. ``None``: not listed, :meth:`IfcFileArchive.announce`
    #: lists them itself.
    older: Optional[tuple] = field(default=None, compare=False)


class IfcFileArchiveError(Exception):
    """The model could not be stored or announced. The graph publish is not affected.

    Attributes:
        may_be_delivered: The announcement timed out and may still have reached the broker
            (librdkafka: possibly persisted), so the object it names has to stay.
    """

    def __init__(self, message: str, may_be_delivered: bool = False):
        super().__init__(message)
        self.may_be_delivered = may_be_delivered


class IfcFileArchive:
    """Stores published IFC models and announces them on :attr:`TOPIC`.

    Attributes:
        TOPIC: This app's public topic, under its own prefix ``ekkodale.gaeco.app-ifc-importer.``.
        TOPIC_CONFIGS: The settings of a compacted platform topic.
        UPSERTED: ``ce_type`` of the state of an upload's file.
        DELETED: ``ce_type`` of the tombstone of a removed upload.
    """

    TOPIC = "ekkodale.gaeco.app-ifc-importer.public.files"
    TOPIC_CONFIGS = {
        "cleanup.policy": "compact",
        "delete.retention.ms": "604800000",
        "segment.ms": "3600000",
        "max.compaction.lag.ms": "3600000",
    }
    UPSERTED = "IfcFileUpserted"
    DELETED = "IfcFileDeleted"

    #: How long an announcement waits for the broker. The graph publish is done by then;
    #: an archive that cannot announce is reported, not retried for minutes.
    FLUSH_TIMEOUT_S = 30
    #: The producer's message.timeout.ms. Shorter than the flush, so no message is still
    #: queued when the flush returns. A timed-out message may still have reached the broker
    #: (it was in flight), so its object is kept - see IfcFileArchiveError.may_be_delivered.
    MESSAGE_TIMEOUT_MS = (FLUSH_TIMEOUT_S - 5) * 1000

    def __init__(
        self,
        s3_client,
        bucket: str,
        producer_factory: Callable[[], Producer],
        logger: logging.Logger,
        source: str = "app-ifc-importer",
    ):
        self.s3 = s3_client
        self.bucket = bucket
        self.logger = logger
        # Created on first use: an idempotent producer asks for its producer id right away,
        # and a refusal (the app's ACLs are not granted yet at a first start) is fatal.
        self._producer_factory = producer_factory
        self._producer: Optional[Producer] = None
        self._producer_lock = threading.Lock()
        #: ``ce_source``: the client id of this app.
        self.source = source

    # -- announcing ------------------------------------------------------------

    async def publish(
        self,
        *,
        import_source_id: str,
        use_case_id: str,
        building_node_id: str,
        project_code: str,
        trade: str,
        file_name: str,
        source_bucket: str,
        source_key: str,
        source_etag: Optional[str] = None,
        file_node_id: Optional[str] = None,
    ) -> ArchivedFile:
        """Copy the model out of the temp bucket, announce it, then drop older versions.

        Args:
            source_etag: The etag of the temp object that was parsed. Another upload under
                the same key in the meantime then fails the copy instead of being archived.

        Raises:
            IfcFileArchiveError: The copy or the announcement failed. The new object is
                removed again in that case, the older version stays.
        """
        archived = await self.store(
            import_source_id=import_source_id,
            use_case_id=use_case_id,
            building_node_id=building_node_id,
            file_name=file_name,
            source_bucket=source_bucket,
            source_key=source_key,
            source_etag=source_etag,
        )

        try:
            await self.announce(
                archived,
                import_source_id=import_source_id,
                use_case_id=use_case_id,
                building_node_id=building_node_id,
                project_code=project_code,
                trade=trade,
                file_name=file_name,
                file_node_id=file_node_id,
            )
        except IfcFileArchiveError as error:
            # An announcement that may have arrived must not name a missing object. A version
            # left behind is only storage; the next publish of the upload drops it.
            if not error.may_be_delivered:
                await self.discard(archived)
            raise

        return archived

    async def store(
        self,
        *,
        import_source_id: str,
        use_case_id: str,
        building_node_id: str,
        file_name: str,
        source_bucket: str,
        source_key: str,
        source_etag: Optional[str] = None,
    ) -> ArchivedFile:
        """Copy the model out of the temp bucket under a key of its own. Announces nothing.

        Args:
            source_etag: The etag of the temp object that was parsed. Another upload under
                the same key in the meantime then fails the copy instead of being archived.

        Raises:
            IfcFileArchiveError: The copy failed; nothing was stored.
        """
        prefix = self._prefix(use_case_id, building_node_id, import_source_id)
        object_key = f"{prefix}{uuid.uuid4()}.ifc"
        # Listed before the copy: a publish of the same upload running at the same time
        # must not drop the version that one is announcing.
        older = await self._keys(prefix)

        copy = {
            "Bucket": self.bucket,
            "Key": object_key,
            "CopySource": {"Bucket": source_bucket, "Key": source_key},
        }
        if source_etag:
            copy["CopySourceIfMatch"] = source_etag
        try:
            result = await asyncio.to_thread(lambda: self.s3.copy_object(**copy))
        except Exception as copy_error:
            raise IfcFileArchiveError(f"Could not store {file_name}: {copy_error}") from copy_error

        etag = result.get("CopyObjectResult", {}).get("ETag") or ""
        return ArchivedFile(self.bucket, object_key, etag.strip('"'), tuple(older))

    async def announce(
        self,
        archived: ArchivedFile,
        *,
        import_source_id: str,
        use_case_id: str,
        building_node_id: str,
        project_code: str,
        trade: str,
        file_name: str,
        file_node_id: Optional[str] = None,
    ) -> None:
        """Announce a stored version, then drop the versions before it.

        Args:
            file_node_id: The GUID of the upload's file reference in the graph, sent as
                ``FileNodeId`` - ``null`` when the upload has none.

        Raises:
            IfcFileArchiveError: The announcement failed. Nothing is dropped; whether the
                new version stays is the caller's decision (see :meth:`discard`).
        """
        event = {
            "ImportSourceId": import_source_id,
            "UseCaseId": use_case_id,
            "BuildingNodeId": building_node_id,
            "ProjectCode": project_code,
            "Trade": trade,
            "Name": file_name,
            "Bucket": archived.bucket,
            "ObjectKey": archived.object_key,
            "Etag": archived.etag,
            "ContentType": IFC_MEDIA_TYPE,
            "FileNodeId": file_node_id,
        }

        await self._send(self.UPSERTED, import_source_id, event)

        older = archived.older
        if older is None:
            prefix = self._prefix(use_case_id, building_node_id, import_source_id)
            older = [key for key in await self._keys(prefix) if key != archived.object_key]
        await self._remove_quietly(older)
        self.logger.info(
            "Announced %s as %s/%s (file node %s; %d older version(s) dropped).",
            file_name, archived.bucket, archived.object_key, file_node_id or "-", len(older),
        )

    async def discard(self, archived: ArchivedFile) -> None:
        """Drop a stored version that is not going to be announced."""
        await self._remove_quietly([archived.object_key])

    async def announce_latest(self, *, sleep=asyncio.sleep, **fields) -> bool:
        """Announce the newest stored version of an upload, asking until the broker confirms.

        What fails here is the broker or the storage, not one file (e.g. the app's ACLs,
        granted by a user at any time), so there is no last attempt. Each attempt reads the
        newest version again: a new version or a deletion may come in while it waits, and
        must not be overwritten with the version read before.

        Args:
            fields: The keyword arguments of :meth:`announce`.

        Returns:
            ``False`` when no version of the upload is stored (any more).
        """
        pause = 1.0
        while True:
            try:
                stored = await self.latest(
                    import_source_id=fields["import_source_id"],
                    use_case_id=fields["use_case_id"],
                    building_node_id=fields["building_node_id"],
                )
                if stored is None:
                    return False
                await self.announce(stored, **fields)
                return True
            except Exception as error:  # noqa: BLE001 - broker or storage not reachable yet
                self.logger.warning(
                    "Could not announce %s again, trying again in %ss: %s", fields["file_name"], pause, error
                )
                await sleep(pause)
                pause = min(pause * 2, 60.0)

    async def latest(
        self, *, import_source_id: str, use_case_id: str, building_node_id: str
    ) -> Optional[ArchivedFile]:
        """The newest stored version of an upload, or ``None`` when none is stored."""
        prefix = self._prefix(use_case_id, building_node_id, import_source_id)
        pages = await asyncio.to_thread(
            lambda: list(
                self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix)
            )
        )
        objects = [item for page in pages for item in page.get("Contents", [])]

        if not objects:
            return None

        newest = max(
            objects,
            key=lambda o: (o.get("LastModified") or datetime.min.replace(tzinfo=timezone.utc), o["Key"]),
        )
        return ArchivedFile(self.bucket, newest["Key"], (newest.get("ETag") or "").strip('"'))

    async def withdraw(self, *, import_source_id: str, use_case_id: str, building_node_id: str) -> None:
        """Write the tombstone of an upload, then drop its stored versions.

        Raises:
            IfcFileArchiveError: The tombstone was not confirmed; the objects stay so a
                retry still has something to name.
        """
        await self._send(self.DELETED, import_source_id, None)
        prefix = self._prefix(use_case_id, building_node_id, import_source_id)
        await self._remove_quietly(await self._keys(prefix))

    # -- the pieces ------------------------------------------------------------

    @staticmethod
    def _prefix(use_case_id: str, building_node_id: str, import_source_id: str) -> str:
        return f"{use_case_id}/{building_node_id}/{import_source_id}/"

    def _ensure_producer(self) -> Producer:
        with self._producer_lock:
            if self._producer is None:
                self._producer = self._producer_factory()
            return self._producer

    def _drop_producer(self, producer: Producer) -> None:
        with self._producer_lock:
            if self._producer is producer:
                self._producer = None

    async def _send(self, ce_type: str, key: str, event: Optional[dict]) -> None:
        """One message, or a tombstone when *event* is ``None``, confirmed by the broker.

        A producer that failed fatally cannot send any more: it is dropped, and the message
        goes once more through a new one.
        """
        headers = [
            ("ce_specversion", b"1.0"),
            ("ce_type", ce_type.encode("utf-8")),
            ("ce_id", str(uuid.uuid4()).encode("utf-8")),
            ("ce_source", self.source.encode("utf-8")),
            ("ce_time", datetime.now(timezone.utc).isoformat(timespec="milliseconds")
             .replace("+00:00", "Z").encode("utf-8")),
        ]
        value = None
        if event is not None:
            headers.append(("content-type", b"application/json"))
            body = {name: item for name, item in event.items() if item is not None}
            value = json.dumps(body, ensure_ascii=False).encode("utf-8")

        for attempt in range(2):
            failures = []
            timed_out = []
            fatal = []

            def on_delivery(error, _message):
                if error is not None:
                    failures.append(str(error))
                    if error.code() == KafkaError._MSG_TIMED_OUT:
                        timed_out.append(error)
                    if _is_fatal(error):
                        fatal.append(error)

            def send() -> int:
                producer = self._ensure_producer()
                try:
                    producer.produce(
                        self.TOPIC,
                        key=key.encode("utf-8"),
                        value=value,
                        headers=headers,
                        on_delivery=on_delivery,
                    )
                    undelivered = producer.flush(self.FLUSH_TIMEOUT_S)
                except KafkaException as exception:
                    if _is_fatal(exception.args[0]):
                        self._drop_producer(producer)
                    raise
                if fatal:
                    self._drop_producer(producer)
                return undelivered

            try:
                undelivered = await asyncio.to_thread(send)
            except KafkaException as send_error:
                if _is_fatal(send_error.args[0]) and attempt == 0:
                    self.logger.warning("The producer failed fatally, sending with a new one: %s", send_error)
                    continue
                raise IfcFileArchiveError(f"Could not announce {ce_type}: {send_error}") from send_error
            except Exception as send_error:
                raise IfcFileArchiveError(f"Could not announce {ce_type}: {send_error}") from send_error

            if fatal and attempt == 0:
                self.logger.warning("The producer failed fatally, sending with a new one: %s", fatal[0])
                continue
            break

        if failures or undelivered:
            raise IfcFileArchiveError(
                f"The broker did not confirm {ce_type} for {key}: "
                + ("; ".join(failures) or f"{undelivered} message(s) undelivered"),
                may_be_delivered=bool(timed_out or undelivered),
            )

    async def _keys(self, prefix: str) -> list:
        """The stored versions under ``prefix``. Empty if they cannot be listed: they are
        only listed to be dropped, and a version left behind is only storage."""
        try:
            pages = await asyncio.to_thread(
                lambda: list(
                    self.s3.get_paginator("list_objects_v2").paginate(
                        Bucket=self.bucket, Prefix=prefix
                    )
                )
            )
        except Exception as listing_error:  # noqa: BLE001
            self.logger.warning("Could not list %s/%s: %s", self.bucket, prefix, listing_error)
            return []
        return [item["Key"] for page in pages for item in page.get("Contents", [])]

    async def _remove_quietly(self, keys) -> None:
        """Drop objects; a failure leaves a stale version behind, which is only storage."""
        for key in keys:
            try:
                await asyncio.to_thread(lambda k=key: self.s3.delete_object(Bucket=self.bucket, Key=k))
            except Exception as removal_error:  # noqa: BLE001
                self.logger.warning("Could not drop %s/%s: %s", self.bucket, key, removal_error)


def _is_fatal(error: KafkaError) -> bool:
    """librdkafka reports a fatal producer error as such, and fails what is queued with ``_FATAL``."""
    return error.fatal() or error.code() == KafkaError._FATAL


def archive_bucket_name(value: Optional[str]) -> str:
    """The bucket for published models; ``ifc-files`` unless configured."""
    return (value or "").strip() or "ifc-files"


def ensure_topic(admin: AdminClient, logger: logging.Logger) -> bool:
    """Create :attr:`IfcFileArchive.TOPIC` with its settings, or correct them.

    Returns:
        Whether the topic was created now - it then holds nothing, and the state of
        every upload has to be published again.
    """
    topic = IfcFileArchive.TOPIC
    created = admin.create_topics([NewTopic(topic, num_partitions=1, config=IfcFileArchive.TOPIC_CONFIGS)])
    try:
        created[topic].result(timeout=30)
        logger.info("Created %s.", topic)
        return True
    except KafkaException as exception:
        if exception.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
            raise

    resource = ConfigResource(
        ResourceType.TOPIC,
        topic,
        incremental_configs=[
            ConfigEntry(name, value, incremental_operation=AlterConfigOpType.SET)
            for name, value in IfcFileArchive.TOPIC_CONFIGS.items()
        ],
    )
    for future in admin.incremental_alter_configs([resource]).values():
        future.result(timeout=30)
    return False
