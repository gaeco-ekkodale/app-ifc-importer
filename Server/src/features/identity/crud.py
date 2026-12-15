# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""Turning IFC identities into the platform-wide GUIDs the graph knows nodes by."""
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
from typing import Dict, Iterable, Iterator, List, NamedTuple, Optional, Sequence, Set, TypeVar
import uuid

from sqlalchemy import and_, delete, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from src.features.identity.models import (
    DeliveredNodeORM,
    DeliveredNodeSourceORM,
    DeliveredRelationORM,
    ImportSourceORM,
)

_logger = logging.getLogger(__name__)


class SourceNodeKey(NamedTuple):
    """What identifies a node inside this importer.

    Attributes:
        classification_identifier: The class URI the node was parsed as.
        source_id: What the IFC file calls it - the GlobalId.
    """

    classification_identifier: str
    source_id: str


@dataclass(frozen=True)
class DeliveredNodeDescriptor:
    """One node an upload wants to deliver, before it has a platform identity."""

    key: SourceNodeKey


class DeliveredRelationKey(NamedTuple):
    """An edge as the graph knows it: two node GUIDs and the property between them.

    Attributes:
        subject_node_id: The GUID the edge starts at.
        property_uri: The ontology object property it expresses.
        object_node_id: The GUID it points at.
    """

    subject_node_id: str
    property_uri: str
    object_node_id: str


class ImportSourceNameTaken(ValueError):
    """Another upload in the same building and discipline already has this name.

    A name is the handle the upload flow finds an upload by, so two uploads
    sharing one would make the next publish under that name replace whichever of
    them the database returned first.
    """


_T = TypeVar("_T")

#: How many IDs go into one ``IN`` list. asyncpg refuses a statement with more
#: than 32767 parameters, and an upload can withdraw more nodes than that.
_CHUNK_SIZE = 5000


def _chunks(items: Sequence[_T], size: int = _CHUNK_SIZE) -> Iterator[Sequence[_T]]:
    for start in range(0, len(items), size):
        yield items[start:start + size]


# ---------------------------------------------------------------------------
# Import sources
# ---------------------------------------------------------------------------

async def create_import_source(
    db: AsyncSession, use_case_id: str, file_name: str, building_node_id: str, trade: str = ""
) -> ImportSourceORM:
    """Record a newly uploaded file and give it an ID of its own."""
    source = ImportSourceORM(
        id=str(uuid.uuid4()),
        use_case_id=use_case_id,
        file_name=file_name,
        building_node_id=building_node_id,
        trade=trade,
    )

    db.add(source)
    await db.commit()
    await db.refresh(source)

    return source


async def get_import_source(db: AsyncSession, import_source_id: str) -> Optional[ImportSourceORM]:
    """The upload with this ID, or ``None``."""
    return await db.get(ImportSourceORM, import_source_id)


async def get_import_sources(
    db: AsyncSession,
    use_case_id: Optional[str] = None,
    building_node_id: Optional[str] = None,
    trade: Optional[str] = None,
) -> Sequence[ImportSourceORM]:
    """The uploads feeding one use case (all of them without one), newest change first.

    Narrowed to one building and one discipline when asked, which is what the
    client shows: models are published against a building from the tab of their
    discipline, and the list under that tab is the list of what was uploaded
    there.
    """
    statement = select(ImportSourceORM)

    if use_case_id:
        statement = statement.where(ImportSourceORM.use_case_id == use_case_id)

    if building_node_id:
        statement = statement.where(ImportSourceORM.building_node_id == building_node_id)

    if trade:
        statement = statement.where(ImportSourceORM.trade == trade)

    result = await db.execute(statement.order_by(ImportSourceORM.updated_at.desc()))

    return result.scalars().all()


async def _find_import_source(
    db: AsyncSession, use_case_id: str, building_node_id: str, file_name: str, trade: str
) -> Optional[ImportSourceORM]:
    """The upload carrying this name in this building and discipline, if any."""
    result = await db.execute(
        select(ImportSourceORM).where(
            ImportSourceORM.use_case_id == use_case_id,
            ImportSourceORM.building_node_id == building_node_id,
            ImportSourceORM.file_name == file_name,
            ImportSourceORM.trade == trade,
        )
    )
    return result.scalars().first()


async def find_or_create_import_source(
    db: AsyncSession,
    use_case_id: str,
    building_node_id: str,
    file_name: str,
    trade: str = "",
) -> ImportSourceORM:
    """The upload this file belongs to, creating it on first publish.

    Keyed on the file name within one building and one discipline, which is the
    handle the upload flow offers: a model is published by name, against a
    building the user picked, from the tab of its discipline. Publishing the same
    name there again is therefore a replacement, and its nodes are diffed against
    what that upload delivered last time - while the same name under another tab
    is a different model that happens to share a file name.

    The ID stays with the upload, so once a client can address one directly it
    can replace it under a different name without any of this changing.

    Two publishes of a new file can both miss the lookup. The unique constraint on
    the handle lets only one of them insert; the other gets an integrity error,
    rolls back and takes the row the first one wrote - the same upload, as if it
    had arrived a moment later. Done by catching the error rather than with an
    ``ON CONFLICT`` clause so it reads the same on Postgres and on SQLite.
    """
    existing = await _find_import_source(db, use_case_id, building_node_id, file_name, trade)

    if existing is None:
        try:
            return await create_import_source(db, use_case_id, file_name, building_node_id, trade)
        except IntegrityError:
            await db.rollback()

            existing = await _find_import_source(
                db, use_case_id, building_node_id, file_name, trade
            )

            # Not a lost race, then, but some other constraint - nothing to recover.
            if existing is None:
                raise

    existing.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(existing)
    return existing


async def rename_import_source(
    db: AsyncSession, import_source_id: str, file_name: str
) -> Optional[ImportSourceORM]:
    """Record what the file is called after a replacement.

    The name is an attribute of the upload, so replacing a file with one that is
    called something else keeps the same upload rather than starting a new one.

    Raises:
        ImportSourceNameTaken: If another upload of the same building and
            discipline is already called that. Taking the name would leave two
            uploads behind one handle; the user has to remove or replace the
            other one instead.
    """
    source = await db.get(ImportSourceORM, import_source_id)

    if source is None:
        return None

    if source.file_name != file_name:
        holder = await _find_import_source(
            db, source.use_case_id, source.building_node_id, file_name, source.trade
        )

        if holder is not None and holder.id != source.id:
            raise ImportSourceNameTaken(
                f"Upload {holder.id} is already called '{file_name}' in this building "
                "and discipline."
            )

    source.file_name = file_name
    source.updated_at = datetime.now(timezone.utc)

    try:
        await db.commit()
    except IntegrityError as error:
        # The check above and the commit are not atomic; the constraint is what
        # actually decides, and losing to a concurrent publish means the same.
        await db.rollback()
        raise ImportSourceNameTaken(
            f"Another upload is already called '{file_name}' in this building and discipline."
        ) from error

    await db.refresh(source)

    return source


async def delete_import_source(db: AsyncSession, import_source_id: str) -> None:
    """Forget the upload itself. Its nodes are withdrawn separately, and first."""
    await db.execute(delete(ImportSourceORM).where(ImportSourceORM.id == import_source_id))
    await db.commit()


# ---------------------------------------------------------------------------
# Delivered nodes
# ---------------------------------------------------------------------------

async def assign_identities(
    db: AsyncSession,
    use_case_id: str,
    import_source_id: str,
    nodes: Sequence[DeliveredNodeDescriptor],
    building_node_id: str = "",
    trade: str = "",
) -> Dict[SourceNodeKey, str]:
    """Give every descriptor a GUID and record that this upload delivers it.

    A node delivered before against this building and discipline keeps the GUID it
    was given, whichever file delivered it; one seen for the first time there gets
    a new one. The same element in another building is another node - an IFC
    GlobalId says nothing outside the file it came from.

    Recording the delivery adds this upload to the ones behind the node and takes
    no other upload off it. What this upload stopped delivering is let go of by
    :func:`release` or :func:`forget`, once the withdrawal has been published.

    Returns:
        The GUID for every key handed in.
    """
    if not nodes:
        return {}

    # Loaded for the whole scope rather than looked up per node: an upload touches
    # most of them anyway, and one query beats tens of thousands of round trips.
    # The rows are small - an identity and a GUID.
    result = await db.execute(
        select(DeliveredNodeORM).where(
            DeliveredNodeORM.use_case_id == use_case_id,
            DeliveredNodeORM.building_node_id == building_node_id,
            DeliveredNodeORM.trade == trade,
        )
    )
    known = {
        SourceNodeKey(row.classification_identifier, row.source_id): row
        for row in result.scalars().all()
    }

    linked = set((await db.execute(
        select(DeliveredNodeSourceORM.delivered_node_id).where(
            DeliveredNodeSourceORM.import_source_id == import_source_id
        )
    )).scalars().all())

    now = datetime.now(timezone.utc)
    assigned: Dict[SourceNodeKey, str] = {}
    links: List[DeliveredNodeSourceORM] = []
    created = 0

    for node in nodes:
        existing = known.get(node.key)

        if existing is None:
            existing = DeliveredNodeORM(
                id=str(uuid.uuid4()),
                use_case_id=use_case_id,
                classification_identifier=node.key.classification_identifier,
                source_id=node.key.source_id,
                building_node_id=building_node_id,
                trade=trade,
                node_id=str(uuid.uuid4()),
                updated_at=now,
            )
            db.add(existing)
            known[node.key] = existing
            created += 1
        else:
            existing.updated_at = now

        # Added next to whichever other upload delivers the node, not in its
        # place: a storey is carried by every model of the building, and handing
        # it to the last one would let removing that model take it away from the
        # rest - while the one that delivered it first forgot it ever had.
        if existing.id not in linked:
            links.append(DeliveredNodeSourceORM(
                delivered_node_id=existing.id, import_source_id=import_source_id
            ))
            linked.add(existing.id)

        assigned[node.key] = existing.node_id

    # The nodes first, so the links have something to point at whatever order the
    # flush would otherwise pick.
    await db.flush()
    db.add_all(links)
    await db.commit()

    _logger.info(
        "Resolved %d node identities for building %s (%s): %d new, %d already known.",
        len(nodes), building_node_id or "-", trade or "-", created, len(nodes) - created,
    )

    return assigned


async def delivered_by(db: AsyncSession, import_source_id: str) -> List[DeliveredNodeORM]:
    """What this upload delivered the last time it ran.

    Read before the new upload assigns its identities, because assigning them
    adds to exactly the rows this has to compare against. It is the "before" half
    of the diff a replacement makes.
    """
    result = await db.execute(
        select(DeliveredNodeORM)
        .join(
            DeliveredNodeSourceORM,
            DeliveredNodeSourceORM.delivered_node_id == DeliveredNodeORM.id,
        )
        .where(DeliveredNodeSourceORM.import_source_id == import_source_id)
    )
    return list(result.scalars().all())


async def delivered_elsewhere(db: AsyncSession, import_source_id: str) -> Set[str]:
    """Which of this upload's nodes another upload delivers too.

    Those are the ones this upload can let go of without anything leaving the
    graph. Asked of the link table as a self-join rather than with a list of IDs:
    the question is about every node the upload has, and that list can be longer
    than a statement is allowed to be.

    Returns:
        The IDs of the :class:`DeliveredNodeORM` rows, not the node GUIDs.
    """
    mine = aliased(DeliveredNodeSourceORM)
    theirs = aliased(DeliveredNodeSourceORM)

    result = await db.execute(
        select(mine.delivered_node_id).distinct()
        .join(theirs, and_(
            theirs.delivered_node_id == mine.delivered_node_id,
            theirs.import_source_id != mine.import_source_id,
        ))
        .where(mine.import_source_id == import_source_id)
    )
    return set(result.scalars().all())


async def release(
    db: AsyncSession, import_source_id: str, nodes: Iterable[DeliveredNodeORM]
) -> int:
    """Record that this upload no longer delivers these nodes.

    For nodes another upload still delivers: they stay in the graph and keep
    their GUID, and only this upload stops being one of the ones behind them. A
    node nobody delivers any more is withdrawn and :func:`forget`-ed instead.
    """
    ids = [node.id for node in nodes]

    for chunk in _chunks(ids):
        await db.execute(delete(DeliveredNodeSourceORM).where(
            DeliveredNodeSourceORM.import_source_id == import_source_id,
            DeliveredNodeSourceORM.delivered_node_id.in_(chunk),
        ))

    await db.commit()

    return len(ids)


async def forget(db: AsyncSession, nodes: Iterable[DeliveredNodeORM]) -> int:
    """Forget delivered nodes, once they have been withdrawn.

    The mapping has to go along with the withdrawal. Keeping it would mean an
    element reappearing in a later upload resolving to a GUID that no longer
    exists anywhere.

    Only for nodes no upload delivers any more - the caller finds those with
    :func:`delivered_elsewhere`. Their links go too: the foreign key would take
    them along on Postgres, but they are deleted here so that it does not depend
    on the database enforcing it.
    """
    ids = [node.id for node in nodes]

    if not ids:
        return 0

    for chunk in _chunks(ids):
        await db.execute(delete(DeliveredNodeSourceORM).where(
            DeliveredNodeSourceORM.delivered_node_id.in_(chunk)
        ))
        await db.execute(delete(DeliveredNodeORM).where(DeliveredNodeORM.id.in_(chunk)))

    await db.commit()

    _logger.info("Forgot %d delivered node(s).", len(ids))

    return len(ids)


# ---------------------------------------------------------------------------
# Delivered relations
# ---------------------------------------------------------------------------

async def relations_delivered_by(
    db: AsyncSession, import_source_id: str
) -> Set[DeliveredRelationKey]:
    """The edges this upload asserted the last time it ran - the "before" of its diff."""
    result = await db.execute(
        select(
            DeliveredRelationORM.subject_node_id,
            DeliveredRelationORM.property_uri,
            DeliveredRelationORM.object_node_id,
        ).where(DeliveredRelationORM.import_source_id == import_source_id)
    )
    return {DeliveredRelationKey(*row) for row in result.all()}


async def relations_asserted_elsewhere(
    db: AsyncSession, import_source_id: str
) -> Set[DeliveredRelationKey]:
    """Which of this upload's edges another upload asserts too.

    Those stay in the graph when this upload drops them, the same way a node
    shared between two files does. A self-join for the same reason as
    :func:`delivered_elsewhere`.
    """
    mine = aliased(DeliveredRelationORM)
    theirs = aliased(DeliveredRelationORM)

    result = await db.execute(
        select(mine.subject_node_id, mine.property_uri, mine.object_node_id).distinct()
        .join(theirs, and_(
            theirs.subject_node_id == mine.subject_node_id,
            theirs.property_uri == mine.property_uri,
            theirs.object_node_id == mine.object_node_id,
            theirs.import_source_id != mine.import_source_id,
        ))
        .where(mine.import_source_id == import_source_id)
    )
    return {DeliveredRelationKey(*row) for row in result.all()}


async def record_relations(
    db: AsyncSession, import_source_id: str, relations: Iterable[DeliveredRelationKey]
) -> None:
    """Replace what this upload is recorded as asserting.

    Called once the upload has been published, never before: recording first
    would make a failed publish look delivered, and the retry would have nothing
    to withdraw a dropped edge against. An empty set is how an upload that is
    being removed stops asserting anything.
    """
    await db.execute(delete(DeliveredRelationORM).where(
        DeliveredRelationORM.import_source_id == import_source_id
    ))

    rows = [
        {
            "import_source_id": import_source_id,
            "subject_node_id": relation.subject_node_id,
            "property_uri": relation.property_uri,
            "object_node_id": relation.object_node_id,
        }
        for relation in relations
    ]

    if rows:
        await db.execute(insert(DeliveredRelationORM), rows)

    await db.commit()
