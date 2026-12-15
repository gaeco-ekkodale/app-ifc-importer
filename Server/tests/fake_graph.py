# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

"""A stand-in for the graph writer that reckons like the event router.

It records every snapshot batch and keeps, per use case and source, what the
source's last snapshot held. A node or relation that no source holds any more is
reported as withdrawn - which is what the router does with it (it archives the
node and tombstones the relation).
"""
from types import SimpleNamespace

from src.graph_writer import GraphDeliveryError

NODE_UPSERTED = "NodeUpserted"
RELATION_UPSERTED = "RelationUpserted"
NODE_WITHDRAWN = "NodeWithdrawn"
RELATION_WITHDRAWN = "RelationWithdrawn"


class FakeWriter:
    """Records snapshot batches and what the router would make of them.

    Attributes:
        snapshots: ``(use_case_id, source, nodes, relations)`` per batch.
        published: Every event in the order sent, followed per batch by what the
            batch withdrew, each with ``event_type`` and ``payload``.
        fail: Raise a :class:`GraphDeliveryError` instead of sending.
        uncertain: The raised error says the batch may have been committed.
    """

    def __init__(self):
        self.snapshots = []
        self.published = []
        self.fail = False
        self.uncertain = False
        self._held = {}  # (use_case_id, source) -> (node ids, relation triples)

    def send_snapshot(self, use_case_id, source, nodes, relations, actor=None):
        if self.fail:
            raise GraphDeliveryError("The batch was not committed.", may_be_committed=self.uncertain)

        self.snapshots.append((use_case_id, source, list(nodes), list(relations)))
        before_nodes, before_relations = self._known(use_case_id)
        self._held[(use_case_id, source)] = (
            {node.node_id for node in nodes},
            {(r.subject, r.predicate, r.object) for r in relations},
        )
        after_nodes, after_relations = self._known(use_case_id)

        for node in nodes:
            self.published.append(SimpleNamespace(
                event_type=NODE_UPSERTED,
                payload=SimpleNamespace(
                    id=node.node_id,
                    classificationIdentifier=node.classification,
                    properties=dict(node.values),
                ),
            ))
        for relation in relations:
            self.published.append(_relation(RELATION_UPSERTED, relation.subject, relation.predicate, relation.object))
        for node_id in sorted(before_nodes - after_nodes):
            self.published.append(SimpleNamespace(event_type=NODE_WITHDRAWN, payload=SimpleNamespace(id=node_id)))
        for triple in sorted(before_relations - after_relations):
            self.published.append(_relation(RELATION_WITHDRAWN, *triple))

        return f"batch-{len(self.snapshots)}"

    def _known(self, use_case_id):
        nodes, relations = set(), set()
        for (use_case, _), (held_nodes, held_relations) in self._held.items():
            if use_case == use_case_id:
                nodes |= held_nodes
                relations |= held_relations
        return nodes, relations


def _relation(event_type, subject, predicate, obj):
    return SimpleNamespace(
        event_type=event_type,
        payload=SimpleNamespace(
            subject=SimpleNamespace(id=subject),
            propertyUri=predicate,
            object=SimpleNamespace(id=obj),
        ),
    )
