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
# Import Delivery
###############################################################################
"""The step between the parsed IFC model and the wire.

Everything upstream of here works in IFC terms - an element, a GlobalId, the
type it was exported as. Everything downstream works in platform terms - a GUID,
a classification identifier, a property identifier. This is where the two meet,
and it is the only place in the service that knows both.

An upload is written as one snapshot batch with the upload's id as ``Source``
(see :mod:`src.graph_writer`): the event router withdraws whatever the upload no
longer carries, and keeps a node or an edge while another upload still delivers
it. The records kept here are the GUIDs and what each upload delivered, for the
identities and for what the client is told was withdrawn.
"""
import asyncio
from dataclasses import dataclass, field
import logging
from typing import Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy.ext.asyncio import AsyncSession

from src.building_attachment import Attachment
from src.features.identity.crud import (
    DeliveredNodeDescriptor,
    DeliveredRelationKey,
    SourceNodeKey,
    assign_identities,
    delivered_by,
    delivered_elsewhere,
    forget,
    record_relations,
    relations_asserted_elsewhere,
    relations_delivered_by,
    release,
)
from src.features.identity.models import DeliveredNodeORM
from src.file_reference import IS_ABOUT, FileReference
from src.graph_writer import GraphDeliveryError, GraphWriter, NodeUpserted, RelationUpserted
from src.models.graph_data_model import GraphDataModel


@dataclass(frozen=True)
class ImportDeliveryResult:
    """What an upload delivered.

    Attributes:
        node_count: Distinct nodes, after elements naming the same thing were
            collapsed.
        relation_count: Distinct relations between them, including the edge to
            the building.
        withdrawn_node_count: Nodes this upload delivered last time and no
            longer does, and that no other upload delivers either - the ones
            actually taken out of the graph.
        batch_id: The snapshot batch the upload was written as.
        withdrawn_relation_count: Edges this upload asserted last time and no
            longer does, between nodes that stay.
        file_node_id: The GUID of the upload's file reference, when it has one.
    """

    node_count: int
    relation_count: int
    withdrawn_node_count: int
    batch_id: str
    withdrawn_relation_count: int = 0
    file_node_id: Optional[str] = None


@dataclass
class _Withdrawal:
    """What an upload letting go of nodes and edges takes out of the graph.

    The router works this out by itself from the snapshots; this is the same
    reckoning for the records and for what the client is told.

    Attributes:
        orphaned: Nodes no upload delivers any more. The router archives them, and
            their identity is forgotten here.
        released: Nodes another upload still delivers. They stay; only this upload
            stops being one of the ones behind them.
        relations: Edges no upload asserts any more, between nodes that stay.
    """

    orphaned: List[DeliveredNodeORM] = field(default_factory=list)
    released: List[DeliveredNodeORM] = field(default_factory=list)
    relations: List[DeliveredRelationKey] = field(default_factory=list)


class GraphDeliveryMayHaveOccurred(Exception):
    """The batch may have been committed, so the graph may already name the new version."""


class ImportDeliveryService:
    """Turns a parsed IFC model into a snapshot batch of the upload."""

    def __init__(self, writer: GraphWriter, logger: Optional[logging.Logger] = None):
        self.writer = writer
        self.logger = logger or logging.getLogger(__name__)

    async def deliver(
        self,
        db: AsyncSession,
        use_case_id: str,
        import_source_id: str,
        graph_data_model: GraphDataModel,
        attachment: Attachment,
        trade: str = "",
        actor: Optional[str] = None,
        file_reference: Optional[FileReference] = None,
    ) -> ImportDeliveryResult:
        """Give every parsed node a platform identity and publish the upload.

        Args:
            db: The session the identity mapping is read and written through.
            use_case_id: The use case being imported into.
            import_source_id: The upload these nodes came from.
            graph_data_model: The parsed IFC model.
            attachment: The edge tying the model to its building.
            trade: The discipline the model was uploaded under. Together with the
                building it scopes the node identities.
            actor: Who triggered the upload, when known.
            file_reference: The archived file of this upload. Delivered as one more
                node of the upload (see :mod:`src.file_reference`), with an edge
                ``mont:isAbout`` to its IfcProject. Left out, the upload has no file
                reference any more.

        Raises:
            ValueError: If the use case is missing, or the model does not contain
                the IfcProject the attachment names.
            GraphDeliveryError: The batch was not committed; nothing of it is visible.
            GraphDeliveryMayHaveOccurred: The batch may have been committed, or recording
                its result failed after it was. The graph may already name the supplied
                file reference, so the caller must not discard it.
        """
        if not use_case_id or not use_case_id.strip():
            raise ValueError("A use case ID is required to deliver an import.")

        nodes, relations = _collapse(graph_data_model)

        if file_reference is not None:
            if file_reference.import_source_id != import_source_id:
                raise ValueError(
                    f"The file reference of upload {file_reference.import_source_id} "
                    f"cannot be delivered by upload {import_source_id}."
                )

            # One more node of the upload, under a key no other upload can have:
            # the node is never shared, and goes with the upload that delivers it.
            nodes[file_reference.key] = file_reference.properties()
            relations.append((file_reference.key, IS_ABOUT, attachment.project_key))

        # The attachment is worked out from the same model, so this only fails if
        # the two were mixed up - but then before anything is written, rather than
        # as a KeyError once the identities have been assigned. A model without an
        # IfcProject is not an upload.
        for key in (attachment.project_key, *attachment.ifc_building_keys):
            if key not in nodes:
                raise ValueError(
                    f"The model has no {key.classification_identifier} "
                    f"'{key.source_id}' to attach to building "
                    f"{attachment.building_node_id}."
                )

        # Read before the identities are assigned, because assigning them adds
        # this upload to every node it carries now - after that, what it carried
        # last time and dropped is indistinguishable from what it still carries.
        previously_delivered = await delivered_by(db, import_source_id)

        identities = await assign_identities(
            db,
            use_case_id,
            import_source_id,
            [DeliveredNodeDescriptor(key) for key in nodes],
            # The scope the GlobalIds are unique within. Without it the same model
            # published against a second building resolves to the first building's
            # nodes and the upload appears to do nothing.
            building_node_id=attachment.building_node_id,
            trade=trade,
        )

        snapshot_nodes: List[NodeUpserted] = [
            NodeUpserted(
                node_id=identities[key],
                classification=key.classification_identifier,
                # Every value the model carried, and nothing else. A property this
                # upload says nothing about stays with whichever source sets it.
                values=(
                    file_reference.properties(identities[key])
                    if file_reference is not None and key == file_reference.key
                    else dict(properties)
                ),
            )
            for key, properties in nodes.items()
        ]

        # In GUIDs, because that is what they are remembered and withdrawn by.
        asserted = [
            DeliveredRelationKey(identities[subject_key], property_uri, identities[object_key])
            for subject_key, property_uri, object_key in relations
        ]
        asserted.extend(self._attachment_relations(attachment, identities))

        # The collapse already drops an edge stated twice; this is for the one to
        # the building, should the model ever state it itself. The record is keyed
        # by the triple and would refuse it a second time.
        asserted = list(dict.fromkeys(asserted))

        # Whatever this upload delivered last time and does not any more.
        withdrawal = await self._withdrawal(
            db,
            import_source_id,
            dropped=[
                delivered for delivered in previously_delivered
                if SourceNodeKey(delivered.classification_identifier, delivered.source_id)
                not in nodes
            ],
            still_asserted=set(asserted),
        )

        try:
            batch_id = await asyncio.to_thread(
                self.writer.send_snapshot,
                use_case_id,
                import_source_id,
                snapshot_nodes,
                [RelationUpserted(r.subject_node_id, r.property_uri, r.object_node_id) for r in asserted],
                actor,
            )
        except GraphDeliveryError as delivery_error:
            if delivery_error.may_be_committed:
                raise GraphDeliveryMayHaveOccurred(str(delivery_error)) from delivery_error
            raise

        try:
            # Only after the batch is committed: forgetting the mapping first would
            # leave a node in the graph that nothing here can name any more.
            await self._settle(db, import_source_id, withdrawal, asserted)
        except Exception as settle_error:
            raise GraphDeliveryMayHaveOccurred(str(settle_error)) from settle_error

        self.logger.info(
            "Delivered %d node(s) and %d relation(s) from upload %s; withdrew %d node(s) "
            "and %d relation(s) that are no longer in it, and left %d node(s) to the "
            "other uploads that still deliver them.",
            len(nodes), len(asserted), import_source_id, len(withdrawal.orphaned),
            len(withdrawal.relations), len(withdrawal.released),
        )

        return ImportDeliveryResult(
            node_count=len(nodes),
            relation_count=len(asserted),
            withdrawn_node_count=len(withdrawal.orphaned),
            batch_id=batch_id,
            withdrawn_relation_count=len(withdrawal.relations),
            file_node_id=identities[file_reference.key] if file_reference is not None else None,
        )

    async def withdraw_all(
        self,
        db: AsyncSession,
        use_case_id: str,
        import_source_id: str,
        actor: Optional[str] = None,
    ) -> int:
        """Withdraw everything an upload ever delivered: an empty snapshot of it.

        Used when the upload itself is removed - the explicit "this model is not
        part of the building any more". The router removes the source from the use
        case: a node another model of the building still delivers - the IfcProject,
        the site, the storeys - stays, and so does an edge another model still
        asserts. What only this upload delivered is archived.

        Returns:
            How many nodes no upload delivers any more.
        """
        delivered = await delivered_by(db, import_source_id)
        withdrawal = await self._withdrawal(
            db, import_source_id, dropped=delivered, still_asserted=set()
        )
        await asyncio.to_thread(
            self.writer.send_snapshot, use_case_id, import_source_id, [], [], actor
        )

        await self._settle(db, import_source_id, withdrawal, ())

        self.logger.info(
            "Withdrew %d node(s) and %d relation(s) of upload %s; %d node(s) stay with "
            "the other uploads that deliver them.",
            len(withdrawal.orphaned), len(withdrawal.relations), import_source_id,
            len(withdrawal.released),
        )

        return len(withdrawal.orphaned)

    @staticmethod
    async def _withdrawal(
        db: AsyncSession,
        import_source_id: str,
        dropped: List[DeliveredNodeORM],
        still_asserted: Set[DeliveredRelationKey],
    ) -> _Withdrawal:
        """Work out what letting go of *dropped* takes out of the graph.

        Reference-counted over the uploads, for nodes and edges alike: a node
        delivered by several files of one building and discipline is shared on
        purpose, and it - or an edge between such nodes - is only withdrawn once
        the last upload behind it lets go.

        An edge with an end that is withdrawn as well is counted with the node.
        """
        shared = await delivered_elsewhere(db, import_source_id)

        withdrawal = _Withdrawal(
            orphaned=[node for node in dropped if node.id not in shared],
            released=[node for node in dropped if node.id in shared],
        )
        deleted = {node.node_id for node in withdrawal.orphaned}

        dropped_relations = (
            await relations_delivered_by(db, import_source_id)
            - still_asserted
            - await relations_asserted_elsewhere(db, import_source_id)
        )
        withdrawal.relations = sorted(
            relation for relation in dropped_relations
            if relation.subject_node_id not in deleted and relation.object_node_id not in deleted
        )

        return withdrawal

    @staticmethod
    async def _settle(
        db: AsyncSession,
        import_source_id: str,
        withdrawal: _Withdrawal,
        asserted: Iterable[DeliveredRelationKey],
    ) -> None:
        """Bring the records in line with what was just published."""
        await forget(db, withdrawal.orphaned)
        await release(db, import_source_id, withdrawal.released)
        await record_relations(db, import_source_id, asserted)

    @staticmethod
    def _attachment_relations(
        attachment: Attachment, identities: Dict[SourceNodeKey, str]
    ) -> List[DeliveredRelationKey]:
        """The edges from the building to the model's IfcBuildings.

        The building end is a GUID this service did not assign and does not own -
        it came from the state topic. Only the edges are written: the building
        already exists in the graph, and this service has nothing to say about
        its values.
        """
        relations = []
        for key in attachment.ifc_building_keys:
            ifc_building_id = identities[key]
            if attachment.building_is_subject:
                subject_id, object_id = attachment.building_node_id, ifc_building_id
            else:
                subject_id, object_id = ifc_building_id, attachment.building_node_id
            relations.append(DeliveredRelationKey(subject_id, attachment.predicate, object_id))
        return relations


def _collapse(
    graph_data_model: GraphDataModel,
) -> Tuple[
    Dict[SourceNodeKey, Dict[str, Optional[str]]],
    List[Tuple[SourceNodeKey, str, SourceNodeKey]],
]:
    """Merge the parsed model into the distinct nodes and relations it asserts.

    The parser already keys elements by GlobalId, so this rarely changes
    anything - but it makes "the last statement about an element wins" a decision
    taken here rather than an accident of processing order at the far end, and it
    drops a relation stated twice instead of sending it twice.
    """
    nodes: Dict[SourceNodeKey, Dict[str, Optional[str]]] = {}

    for node in graph_data_model.nodes:
        key = SourceNodeKey(node.classificationIdentifier, node.id)
        nodes.setdefault(key, {}).update(node.properties)

    relations: List[Tuple[SourceNodeKey, str, SourceNodeKey]] = []
    seen = set()

    for relation in graph_data_model.relations:
        triple = (
            SourceNodeKey(
                relation.subject.classificationIdentifier, relation.subject.id
            ),
            relation.propertyUri,
            SourceNodeKey(
                relation.object.classificationIdentifier, relation.object.id
            ),
        )

        # Both ends have to be nodes of this model. The parser only ever relates
        # what it parsed, but a relation pointing at something absent would raise
        # a KeyError on the identity lookup - a dropped edge is the better outcome
        # than a failed upload.
        if triple[0] not in nodes or triple[2] not in nodes:
            continue

        if triple in seen:
            continue

        seen.add(triple)
        relations.append(triple)

    return nodes, relations
